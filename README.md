# growth-ops-watch

A watcher for a growth team's automations and partner payouts. It reads one day of n8n executions, Make scenario logs, the payouts the internal app calculated and the payment processor's statement, and reports what broke, with the source rows behind each alert.

Built as a work sample for the JoomPulse growth team.

## Why it exists

The failures that cost the most in a stack of n8n, Make and an internal app are the ones that log nothing. A scheduled scenario stops firing. A workflow fails four times overnight and nobody opens the executions tab. The processor sends a payout twice, or takes a new fee off every payment, and the partner notices before the team does.

The tool checks for these on every run and returns exit code `1` on anything critical, so a scheduler (or n8n itself) can page someone. The payout checks compare the app's numbers with the processor's line by line, and then the day's totals.

## Run it

Python 3.11 or newer, no dependencies to run. `pytest` only for the tests.

```
python -m growth_ops_watch          # checks data/ and writes alerts/2026-12-16.md and .html
python -m pytest                    # 173 tests
```

`python scripts/generate_data.py` rebuilds the sample data from a fixed seed. Other options: `--data`, `--config`, `--out`, `--date`, and `--as-of` to run it partway through a day.

Exit codes: `0` no critical alerts, `1` at least one critical alert, `2` the watcher itself is broken (unreadable input or config, or any unexpected error). A crash never returns `1`.

## What it checks

| Check | Catches | Default |
|---|---|---|
| `consecutive_failures` | A flow failing N runs in a row | 3 |
| `missing_runs` | A scheduled flow that went quiet, or an event-driven flow with no runs all day | gap over 1.5x its interval |
| `slow_run` | A run far slower than that flow's usual | over 3x the median |
| `duplicate_payout` | The same payout paid twice | any |
| `payout_unmatched` | Calculated but not paid, paid but not calculated, a different amount, or a different partner | over 50.00; critical over 1,000.00 |
| `daily_total_mismatch` | Money missing from the day's totals that none of the alerts above explains | over 50.00 unexplained |

Every threshold lives in [config.toml](config.toml), with the list of flows and how often each should run. A flow listed there that never appears in the data is still checked, which is how a fully silent flow gets caught. Unknown or mistyped settings stop the run with exit `2` instead of falling back to a default. Full rules in [SPEC.md](SPEC.md).

## Input formats

- **n8n:** the response of the public API `GET /api/v1/executions`, as returned. If `nextCursor` is set the run stops: the checks need every page. A failure whose `retrySuccessId` is set was completed by a retry and does not count towards a streak.
- **Make:** the response of `GET /api/v2/scenarios/{scenarioId}/logs` for each scenario, keyed by the numeric `scenarioId` (a renamed scenario keeps its id). Status 1/2/3, `duration` in ms. Log rows that are not executions, such as a scenario edit, are skipped.
- **Payouts:** CSV exports from the app and the processor. Only the day's batch is compared (by `period_end` and `paid_at`).

On the real systems, two settings matter. n8n has to save successful executions (`EXECUTIONS_DATA_SAVE_ON_SUCCESS` not `none`), or every flow looks silent. Make leaves out "check runs" (a polling trigger that found nothing) unless the request passes `showCheckRuns=true`, so a quiet polling scenario would look silent too.

## Example output

From [examples/run_2026-12-16.txt](examples/run_2026-12-16.txt), on the sample day with planted failures:

```
growth-ops-watch 2026-12-16: 5 critical, 5 warning.
  [CRITICAL] consecutive_failures   Marketplace stock sync (n8n): 4 failed runs in a row since 20:01 UTC, still failing at the last run (23:01 UTC).
  [CRITICAL] missing_runs           Shopee orders import (make): No run since 18:05 UTC: silent for 5.9 h at the end of the window; it should run every 60 minutes.
  [CRITICAL] duplicate_payout       payout PO-20261216-007 (partner P-1007): Paid 2 times by the processor; 763.67 USD paid more than once.
  [CRITICAL] payout_unmatched       payout PO-20261216-015 (partner P-1015): Calculated 1,840.00 USD but no paid row in the processor statement.
  [CRITICAL] daily_total_mismatch   daily payout total (USD): App calculated 44,386.47 USD across 40 payouts; processor paid 43,651.24 USD across 40 rows. Difference -735.23 USD, of which -66.90 is not explained by any alert above.
  [WARNING ] consecutive_failures   Mercado Livre listings refresh (make): 3 failed runs in a row between 03:30 UTC and 05:30 UTC; it recovered afterwards.
  ...
```

The full report, with the evidence rows and a suggested action for each alert, is in [examples/2026-12-16.md](examples/2026-12-16.md) and [examples/2026-12-16.html](examples/2026-12-16.html). The clean day ([examples/2026-12-15.md](examples/2026-12-15.md)) reports nothing and exits `0`.

The daily total alert is there for one planted failure: from the 11th payout on, the processor takes 2.00 off every payment. No single row is anywhere near the 50.00 per-payout threshold, so only the total can see it. The report separates the 668.33 the payout alerts already explain from the 66.90 nobody has explained yet.

When it runs every hour with `--as-of`, the payout checks wait until the batch is due. [examples/run_2026-12-16_as_of_0800.txt](examples/run_2026-12-16_as_of_0800.txt) shows the 08:00 run: one warning, and the report says the payout checks did not run yet and why.

## Sample data

[scripts/generate_data.py](scripts/generate_data.py) writes a day of data (3 n8n workflows, 3 Make scenarios, 40 partner payouts) with ten failures planted on purpose, listed in [data/PLANTED_FAILURES.md](data/PLANTED_FAILURES.md). Both days also carry noise that must not alert: a failure completed by a retry, two failures in a row, an execution `waiting` for approval, a scenario edit in the Make log, a failed payment retried, a payout 0.40 short and a 12.50 payout not paid. `data/clean_day/` has the same noise and no failures.

The tests check that each planted failure is reported with the right check and severity, that nothing else is reported, and that the clean day is quiet. Because the same code wrote the data and the checks, they also build 60 clean days and 20 planted days from other seeds and expect the same result on each.

## How this was built

1. **Spec first.** [SPEC.md](SPEC.md) set the problem, who reads the report, each check, what is out of scope and the acceptance criteria before any code.
2. **A coding agent implemented it.** I gave the brief: which sources, which checks, what counts as done. Claude Code wrote the spec, the code, the data generator and the tests. The first version took minutes, and the git history shows that.
3. **An adversarial review by a second agent**, with a clean context and the brief to find what a demanding reviewer would reject. It ran the tool on edited copies of the data and checked the Make API documentation. It found real problems: the noise the docs called harmless raised a critical alert on a clean day, a bad config value crashed with the exit code that means "critical alert", the Make input format was invented, and an hourly run as the README then suggested gave 28 false criticals before the payout batch went out.
4. **Reproduce, then fix.** Six of the findings went into [tests/test_review_findings.py](tests/test_review_findings.py) as failing tests in their own commit, before any fix. The next commit fixed them all and changed the Make input to the real API response. [SPEC.md](SPEC.md) section 9 lists each finding and the change.

## What I would do next with access to the real systems

- Replace the file loaders with calls to the n8n and Make APIs, reading every page for the last 24 hours. The checks do not change.
- Save one real response from each system as a test fixture. The sample data follows the documented formats, but it has not been checked against a live instance.
- Pull payouts from the internal app's database and the statement from the processor's API instead of CSV exports.
- Send critical alerts to Slack with a link to the failed execution, and keep the daily report as a digest.
- Keep a short history so `slow_run` compares against last week, not just today.
- Run it against a copy of production data for a week and tune the thresholds before anyone gets paged by it.

## About me

I'm Marco Cotas. I work with AI coding agents (Claude Code) and don't write code by hand. Working alone with AI agents, I built AI Work Central, a jobs site for AI training work with a daily Python pipeline over 20+ platforms, running on Cloudflare. At FlopHero (a poker SaaS) I helped build the internal CRM that our AI agents read and write, and I caught that it had not recorded a new customer in three months while Stripe showed 11.
