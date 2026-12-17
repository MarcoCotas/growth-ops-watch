# growth-ops-watch

A watcher for a growth team's automations and partner payouts. It reads one day of n8n executions, Make scenario runs, the payouts the internal app calculated and the payment processor's statement, and reports what broke before a person notices.

Built as a work sample for the JoomPulse growth team.

## Why it exists

When a growth team runs on n8n, Make and an internal app, most failures are quiet. A scenario stops firing and logs no error. A workflow fails four times overnight and nobody opens the executions tab. A partner gets paid twice, or not at all, and the first person to notice is the partner.

This tool checks for those cases every time it runs, shows the source rows behind each alert, and returns a non-zero exit code on anything critical, so a scheduler (or n8n itself) can page someone. The payout checks compare the app's numbers with the processor's numbers instead of trusting either one.

## Run it

Python 3.11 or newer, no dependencies to run. `pytest` only for the tests.

```
python -m growth_ops_watch          # checks data/ and writes alerts/2026-12-16.md and .html
python -m pytest                    # 52 tests
```

`python scripts/gerar_dados.py` rebuilds the sample data from a fixed seed. Other options: `--data`, `--config`, `--out`, `--date`, and `--as-of` to run it partway through a day.

Exit codes: `0` no critical alerts, `1` at least one critical alert, `2` the inputs or config could not be read (the watcher itself is broken).

## What it checks

| Check | Catches | Default |
|---|---|---|
| `consecutive_failures` | A flow failing N runs in a row | 3 |
| `missing_runs` | A scheduled flow that went quiet | gap over 1.5x its interval |
| `slow_run` | A run far slower than usual | over 3x the median |
| `duplicate_payout` | The same payout paid twice | any |
| `payout_unmatched` | Calculated but not paid, paid but not calculated, or a different amount | over 50.00; critical over 1,000.00 |
| `daily_total_mismatch` | The day's totals disagree between the app and the processor | over 1.00 |

Every threshold lives in [config.toml](config.toml), along with the list of flows and how often each should run. A flow listed there that never appears in the data is still checked, which is how a fully silent flow gets caught. Full rules in [SPEC.md](SPEC.md).

## Example output

From [examples/run_2026-12-16.txt](examples/run_2026-12-16.txt), on the sample day with planted failures:

```
growth-ops-watch 2026-12-16: 5 critical, 5 warning.
  [CRITICAL] consecutive_failures   Partner payouts sync (n8n): 4 failed runs in a row since 20:01 UTC, still failing at the last run (23:01 UTC).
  [CRITICAL] missing_runs           Shopee orders import (make): No run since 18:05 UTC: silent for 5.9 h at the end of the window; it should run every 60 minutes.
  [CRITICAL] duplicate_payout       payout PO-20261216-007 (partner P-1007): Paid 2 times by the processor; 662.95 USD paid more than once.
  [CRITICAL] payout_unmatched       payout PO-20261216-015 (partner P-1015): Calculated 1,840.00 USD but no paid row in the processor statement.
  [CRITICAL] daily_total_mismatch   daily payout total: App calculated 52,257.13 USD across 40 payouts; processor paid 51,477.18 USD across 40 rows. Difference -779.95 USD.
  [WARNING ] consecutive_failures   Mercado Livre listings refresh (make): 3 failed runs in a row between 03:30 UTC and 05:30 UTC; it recovered afterwards.
  ...
```

The full report, with the evidence rows and a suggested action for each alert, is in [examples/2026-12-16.md](examples/2026-12-16.md) and [examples/2026-12-16.html](examples/2026-12-16.html). The clean day ([examples/2026-12-15.md](examples/2026-12-15.md)) reports nothing and exits `0`.

Note the total: the processor paid 40 rows and the app calculated 40 payouts, so a row count would say everything matches. The amounts do not. The report also splits the 779.95 gap into the 767.05 the payout alerts already explain and the 12.90 left over from small differences below the threshold.

## Sample data

[scripts/gerar_dados.py](scripts/gerar_dados.py) writes a realistic day (3 n8n workflows in the n8n API export format, 3 Make scenarios, 40 partner payouts) with ten failures planted on purpose, listed in [data/FALHAS_PLANTADAS.md](data/FALHAS_PLANTADAS.md). It also plants normal noise that must not alert: a single failed run, n8n executions in `waiting`, a failed payment followed by a successful retry, and a 0.40 difference on one payout. A second day in `data/clean_day/` has no failures.

The tests check that each planted failure is reported with the right check and severity, that nothing else is reported, and that the clean day is quiet. They also check that the committed data still matches what the generator produces.

## How this was built

1. **Spec first.** [SPEC.md](SPEC.md) was written and committed before any code: the problem, who reads the report, each check and its threshold, what is out of scope, and the acceptance criteria. The commit history shows the order.
2. **A coding agent implemented it.** I gave the brief: which sources, which checks, what counts as done. Claude Code wrote the spec, the code, the data generator and the tests from it, in small commits.
3. **Tests are the acceptance criteria.** Each criterion in the spec maps to tests. Writing the bad-input tests found a real bug: a CSV row with an unquoted thousands separator was read with shifted columns instead of failing. It now stops with exit code `2`. That is in the commit history too.
4. **Review by another agent.** A second agent, with a clean context, reviewed the code against the spec before this was called done.

## What I would do next with access to the real systems

- Replace the file loaders with the n8n public API (`GET /executions`) and the Make API, reading the last 24 hours on each run. The checks do not change.
- Pull payouts from the internal app's database and the statement from the processor's API instead of CSV exports.
- Send critical alerts to Slack with a link to the failed execution, and keep the daily report as a digest.
- Run it every hour from a scheduler, with `--as-of` set to the current time.
- Keep a short history so `slow_run` compares against last week, not just today.
- First run it against a copy of production data for a week and tune the thresholds until the noise is gone, before anyone gets paged by it.

## About me

I'm Marco Cotas. I work with AI coding agents (Claude Code) and don't write code by hand. Working alone with AI agents, I built AI Work Central, a jobs site for AI training work with a daily Python pipeline over 20+ platforms, running on Cloudflare. At FlopHero (a poker SaaS) I helped build the internal CRM that our AI agents read and write, and I caught that it had not recorded a new customer in three months while Stripe showed 11.
