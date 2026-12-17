# growth-ops-watch: specification

Status: written before any code. The tests in `tests/` are the acceptance criteria listed at the end.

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
| `n8n_executions.json` | n8n executions export | The shape returned by the n8n public API `GET /executions`: `{"data": [...], "nextCursor": ...}`, each item with `id`, `workflowId`, `status` (`success`, `error`, `waiting`), `startedAt`, `stoppedAt` |
| `make_runs.csv` | Make scenario log | `scenario, run_id, status, operations, started_at` |
| `payouts_calculated.csv` | Internal app | `payout_id, partner_id, amount, currency, period_end` |
| `processor_statement.csv` | Payment processor statement | `transaction_id, payout_id, partner_id, amount, currency, paid_at, status` |

Timestamps are ISO 8601 in UTC. Money is read as exact decimals, never floats.

Which flows exist, and how often each is supposed to run, comes from `config.toml`, not from the data. A flow that is missing from the data entirely is exactly the case the tool must catch.

## 4. Checks

Every check has a stable name, a severity rule and thresholds in `config.toml`.

| Check | What it finds | Default threshold | Severity |
|---|---|---|---|
| `consecutive_failures` | A flow failed N runs in a row | N = 3 | Critical if the streak is still going at the end of the window; warning if the flow recovered |
| `missing_runs` | A scheduled flow was silent for longer than its interval allows | gap > interval x 1.5 | Critical if the flow is still silent at the end of the window; warning if it came back |
| `slow_run` | A run took much longer than that flow usually does | > 3 x median duration, with at least 5 finished runs to compute the median | Warning |
| `duplicate_payout` | The same payout was paid more than once by the processor | any | Critical |
| `payout_unmatched` | Calculated and not paid, paid and not calculated, or paid a different amount | amount (or difference) above 50.00 | Critical above 1,000.00, warning below |
| `daily_total_mismatch` | The day's total calculated differs from the day's total paid | difference above 1.00 | Critical |

Notes on the rules:

- `waiting` executions in n8n are neither a failure nor a success. They do not break or extend a failure streak, but they do count as "the flow ran" for `missing_runs`.
- Only processor rows with `status = paid` count as paid. Rows with `status = failed` or `reversed` are ignored for totals.
- `missing_runs` only applies to flows with a schedule. Event-driven flows (for example, onboarding emails) have no schedule and are never "silent".
- Small differences below the thresholds are left out on purpose. They still show up in the daily total check if they add up.
- Added during the build: the `daily_total_mismatch` alert splits the difference into the part already explained by `duplicate_payout` and `payout_unmatched`, and the part left over from small differences. A person approving payouts needs to know whether the alerts above account for the whole gap.

## 5. Output

- `alerts/YYYY-MM-DD.md` and `alerts/YYYY-MM-DD.html`, one section per alert, critical first.
- Each alert has: check name, severity, the flow or payout it is about, a one-line summary, the evidence (the actual source rows, with file and line number or execution id), and a suggested action.
- A day with no alerts still writes a report saying so, so the absence of a file is never mistaken for "all good".
- Exit code: `0` no critical alerts (warnings allowed), `1` at least one critical alert, `2` the inputs or config could not be read. A scheduler can page on `1` and treat `2` as "the watcher itself is broken".

## 6. Out of scope (for this version)

- Calling the n8n, Make or processor APIs directly. The loaders read exports; swapping them for API clients is the next step, not this one.
- Sending alerts to Slack or email.
- Multi-currency conversion. A payout with a different currency on each side is reported as an amount mismatch.
- Fixing anything. The tool reports and suggests; a person decides.
- Historical baselines across days. The median for `slow_run` is computed within the window.

## 7. Sample data

`scripts/gerar_dados.py` builds a realistic day of data with a fixed random seed, so every run produces the same files. It writes two days:

- `data/` : a day with failures planted on purpose, documented in `data/FALHAS_PLANTADAS.md`. It also plants noise that must NOT alert (differences below thresholds, `waiting` runs).
- `data/clean_day/` : a normal day with no problems.

## 8. Acceptance criteria

1. Every planted failure in `data/` is reported by the check that should catch it, with the expected severity.
2. Nothing else is reported for that day (no false alarms from the planted noise).
3. The clean day produces zero alerts and exit code `0`.
4. The planted day produces exit code `1`.
5. Missing or unreadable input produces exit code `2` and a clear message.
6. Each check has a unit test on a small hand-written input, including the boundary of its threshold.
7. Changing a threshold in `config.toml` changes the result (tested for at least one check).
8. The report files are written, and each alert in them shows its evidence rows.
