# growth-ops-watch

A watcher for a growth team's automations and partner payouts. It reads one day of n8n executions, Make scenario logs, the payouts the internal app calculated and the payment processor's statement, and reports what broke, with the source rows behind each alert. Since 2026-12-17 it also checks last month's partner commissions against the rules of the JoomPulse partner programme.

Built as a work sample for the JoomPulse growth team.

A one-page summary of the sample day's report, with the three costliest commission errors first, is in [docs/index.html](docs/index.html) and [docs/one-pager.pdf](docs/one-pager.pdf). `python scripts/build_demo_page.py --pdf` writes both from the watcher's own alerts on `data/`, so no number on them is typed by hand; a test fails if the committed page no longer matches what the script writes.

## Why it exists

The failures that cost the most in a stack of n8n, Make and an internal app are the ones that log nothing. A scheduled scenario stops firing. A workflow fails four times overnight and nobody opens the executions tab. The processor sends a payout twice, or takes a new fee off every payment, and the partner notices before the team does.

The tool checks for these on every run and returns exit code `1` on anything critical, so a scheduler (or n8n itself) can page someone. The payout checks compare the app's numbers with the processor's line by line, and then the day's totals.

## Run it

Python 3.11 or newer, no dependencies to run. `pytest` only for the tests.

```
python -m growth_ops_watch          # checks data/ and writes alerts/2026-12-16.md and .html
python -m pytest                    # 287 tests
```

`python scripts/generate_data.py` rebuilds the sample data from a fixed seed. Other options: `--data`, `--config`, `--out`, `--date`, `--as-of` to run it partway through a day, and `--no-memory` (see Partner commissions).

Exit codes: `0` no critical alerts, `1` at least one critical alert, `2` the watcher itself is broken (unreadable input or config, or any unexpected error). A crash never returns `1`.

## What it checks

| Check | Catches | Default |
|---|---|---|
| `consecutive_failures` | A flow failing N runs in a row | 3 |
| `missing_runs` | A scheduled flow that went quiet, or an event-driven flow with no runs all day | gap over 1.5x its interval |
| `slow_run` | A run far slower than that flow's usual | over 3x the median and at least 10 s |
| `duplicate_payout` | The same payout paid twice | any |
| `payout_unmatched` | Calculated but not paid, paid but not calculated, a different amount, or a different partner | over 50.00; critical over 1,000.00 |
| `daily_total_mismatch` | Money missing from the day's totals that none of the alerts above explains | over 50.00 unexplained |
| `partner_commissions` | Last month's partner commissions: wrong level applied, a missed level-up, an amount that is not base x rate, a base that is not the month's charge, a subscription paid twice, commission on a cancelled subscription, a coupon on two partners or on none, commission not paid | the programme's level table, BRL |

Every threshold lives in [config.toml](config.toml), with the list of flows and how often each should run. A flow listed there that never appears in the data is still checked, which is how a fully silent flow gets caught. Unknown or mistyped settings stop the run with exit `2` instead of falling back to a default. Full rules in [SPEC.md](SPEC.md).

## Partner commissions (added 2026-12-17)

The JoomPulse partner programme pays a recurring commission on every active subscription a partner brings in, at a rate that rises from 20% to 50% as the revenue they generated passes R$ 6.000, R$ 15.000, R$ 40.000 and so on up to R$ 1.000.000. Partners see on their dashboard who subscribed with their coupon, how much it earned and how far they are from the next level, so a wrong level is something they can spot themselves.

The rules are transcribed word for word from the public page, with the date it was read, in [docs/joompulse-partner-rules.md](docs/joompulse-partner-rules.md). The page leaves some things open (whether a level starts at or above its bound, from when a new rate applies, when commissions are paid). Each open point is listed there with the reading the check uses and why. Where the page allows two readings the check takes the one under which it accuses less, or, where neither clearly accuses less, the most literal one: two points are taken literally, that levels 2 and 9 add a prize and no higher rate (D), and that a month's commission needs a charge in that month, so a customer charged on 7 October who cancels on 5 November earns no November commission (F). Revenue exactly on a level bound accepts either level. The payment date (day 10 of the next month) is our assumption, not the page's, and is a setting.

Each commission line is checked in steps, and each step is measured from the one before, so no centavo is counted by two alerts: is the line paid twice, is the subscription charged that month, is the amount the line's own base times its rate, is the base what the subscription was charged, is the rate the rate of the level reached. The level is judged by the rate paid; a right rate under a wrong level label is a warning, since no money is wrong.

The check runs every day from day 10 to the end of the month on the same month's data. So that an unfixed error pages someone once and not every morning, the command line keeps `partner_commissions_seen.json` in the `--out` folder: an error already reported on an earlier day stays in the report as a warning that says when it was first reported. A rerun of the same day, or a changed amount, is critical again. `--no-memory` turns this off.

On the sample day it finds the eight planted commission failures:

```
  [CRITICAL] partner_commissions    coupon CUPOM-09: Coupon CUPOM-09 is attributed to 2 partners (PARC-09, PARC-10). ...
  [CRITICAL] partner_commissions    partner PARC-05, 2026-11: should have moved up a level: November 2026 was paid at 30% (recorded as level 4), but the partner had already reached level 5 (35%). Revenue from this partner's subscribers before November 2026: R$ 40,750.00, which is level 5 (35%). Underpaid by R$ 207.50 on 9 line(s); also check that the level 5 prize was given.
  [CRITICAL] partner_commissions    partner PARC-07, 2026-11: wrong level applied: November 2026 was paid as level 5 at 35% on 3 line(s). Revenue from this partner's subscribers before November 2026: R$ 8,900.00, which is level 3 (25%). Overpaid by R$ 110.00.
  [CRITICAL] partner_commissions    partner PARC-08, 2026-11: commission on a subscription that paid nothing: Paid R$ 125.00 of commission for November 2026 on 1 subscription(s) that were not charged that month: SUB-0803 was cancelled on 2026-10-18. ...
  [CRITICAL] partner_commissions    partner PARC-11, 2026-11: commission not paid: 3 subscription(s) of this partner were charged R$ 450.00 in November 2026 and no commission was paid on them: R$ 90.00 owed at 20% (level 1). ...
  [CRITICAL] partner_commissions    partner PARC-13, 2026-11: amount does not match base x rate: ... SUB-1301 R$ 500.00 x 25% = R$ 125.00, paid R$ 152.00. Overpaid by R$ 27.00.
  [CRITICAL] partner_commissions    partner PARC-14, 2026-11: base does not match the charge: ... SUB-1402 base R$ 500.00, charged R$ 300.00 (Pro, R$ 300.00/month). At the rate paid, overpaid by R$ 40.00.
  [CRITICAL] partner_commissions    partner PARC-15, 2026-11: paid twice for the same subscription: ... (SUB-1501): 1 extra line(s), R$ 30.00 paid more than once. ...
```

The partners, coupons, plans, prices and amounts are all invented; only the level table and the rules come from JoomPulse. Full rules and acceptance criteria in [SPEC.md](SPEC.md) section 10.

## Live run against a real n8n (added 2026-12-17)

Everything above runs on generated data. To check the n8n side against the real thing, the watcher can now read executions straight from an n8n instance's REST API (`GET /api/v1/executions` with the `X-N8N-API-KEY` header), following `nextCursor` until the last page.

On 2026-12-17 a real n8n 2.50.15 ran on one laptop, reachable only from it (127.0.0.1), with four small workflows created through its API. They ran for about 24 minutes and n8n recorded 62 executions. The workflows and their failures were staged for the demo: one calls a local port where nothing listens, one waits 30 s instead of 2 s on every fifth minute, and one was switched off at 11:10 UTC. The executions, their statuses and their times are n8n's own. Details in [data/n8n_real/SOURCE.md](data/n8n_real/SOURCE.md).

The export was read in 3 pages of 25 and saved as [data/n8n_real/n8n_executions.json](data/n8n_real/n8n_executions.json). The watcher on it ([examples/n8n_real/run_from_export.txt](examples/n8n_real/run_from_export.txt)):

```
growth-ops-watch 2026-12-17: 2 critical, 5 warning.
  [CRITICAL] consecutive_failures   Coupon attribution sync (n8n): 24 failed runs in a row since 10:57 UTC, still failing at the last run (11:20 UTC).
  [CRITICAL] missing_runs           Partner signups to CRM (n8n): No run since 11:09 UTC: silent for 12 min at the end of the window; it should run every minute.
  [WARNING ] slow_run               Commission statement build (n8n): Run at 11:00 UTC took 30 s, 15x the usual 2 s (median of 24 runs).
  ... four more slow runs, at 11:05, 11:10, 11:15 and 11:20
```

The hourly workflow stays quiet, as it should. The first run against the live instance also found two false alerts the generated data had never triggered: a run of 0.5 s flagged as 5x slower than its usual 0.1 s, and a five-minute gap printed as "0.1 h". Both were reproduced as failing tests in [tests/test_live_n8n_findings.py](tests/test_live_n8n_findings.py) and then fixed (runs under 10 s are never slow; short gaps are shown in minutes). The run above is after the fix.

To reproduce on your own machine (Python 3.11+, Node.js 24+; the first start installs n8n into .n8n-local/, a few minutes and about 1 GB):

```
python scripts/n8n_local/start_n8n.py      # n8n on 127.0.0.1:5678, leave it running
python scripts/n8n_local/setup_n8n.py      # owner, API key into .env, four workflows; writes config.n8n_local.toml
python -m growth_ops_watch --n8n-api --n8n-only --config config.n8n_local.toml --since <time printed by setup>
```

The setup prints the third command with the right `--since`. Wait 20 minutes or so before running it; when reading live it checks up to the current time. These three commands were run from an empty `.n8n-local/` on 2026-12-17: the install took about 4 minutes, and 7 minutes after setup the watcher read 21 executions and reported the failing workflow (critical) and two slow runs. `python scripts/n8n_local/setup_n8n.py switch-off "Partner signups to CRM"` switches one workflow off to see the silent-flow alert. `python -m growth_ops_watch.n8n_api --out <file>` saves an export instead of checking it. The key lives only in `.env`, which git ignores; it is sent in the request header and never printed or written anywhere else.

## Input formats

- **n8n:** the response of the public API `GET /api/v1/executions`, as returned. If `nextCursor` is set the run stops: the checks need every page. With `--n8n-api` the watcher fetches every page itself; with `--n8n-only` it reads nothing else. A failure whose `retrySuccessId` is set was completed by a retry and does not count towards a streak.
- **Make:** the response of `GET /api/v2/scenarios/{scenarioId}/logs` for each scenario, keyed by the numeric `scenarioId` (a renamed scenario keeps its id). Status 1/2/3, `duration` in ms. Log rows that are not executions, such as a scenario edit, are skipped.
- **Payouts:** CSV exports from the app and the processor. Only the day's batch is compared (by `period_end` and `paid_at`).
- **Partner commissions:** `subscriptions.json` (a billing export: partner, coupon, customer, plan, monthly price in BRL, active or cancelled, start and cancellation dates) and `partner_commissions_paid.csv` (one line per subscription per month: base, level, rate, amount). Both formats are ours; the real ones depend on the billing system.

On the real systems, two settings matter. n8n has to save successful executions (`EXECUTIONS_DATA_SAVE_ON_SUCCESS` not `none`), or every flow looks silent. Make leaves out "check runs" (a polling trigger that found nothing) unless the request passes `showCheckRuns=true`, so a quiet polling scenario would look silent too.

## Example output

From [examples/run_2026-12-16.txt](examples/run_2026-12-16.txt), on the sample day with planted failures. The flow names (Shopee, Mercado Livre, marketplace stock) and the USD partner payouts are a generic example of a growth team's stack, not JoomPulse's own systems; the watcher checks whatever flows `config.toml` lists. Only the commission part is built on JoomPulse's published rules.

```
growth-ops-watch 2026-12-16: 13 critical, 5 warning.
  [CRITICAL] consecutive_failures   Marketplace stock sync (n8n): 4 failed runs in a row since 20:01 UTC, still failing at the last run (23:01 UTC).
  [CRITICAL] missing_runs           Shopee orders import (make): No run since 18:05 UTC: silent for 5.9 h at the end of the window; it should run every 60 minutes.
  [CRITICAL] duplicate_payout       payout PO-20261216-007 (partner P-1007): Paid 2 times by the processor; 763.67 USD paid more than once.
  [CRITICAL] payout_unmatched       payout PO-20261216-015 (partner P-1015): Calculated 1,840.00 USD but no paid row in the processor statement.
  [CRITICAL] daily_total_mismatch   daily payout total (USD): App calculated 44,386.47 USD across 40 payouts; processor paid 43,651.24 USD across 40 rows. Difference -735.23 USD, of which -66.90 is not explained by any alert above.
  [CRITICAL] partner_commissions    ... eight alerts, shown in Partner commissions above
  [WARNING ] consecutive_failures   Mercado Livre listings refresh (make): 3 failed runs in a row between 03:30 UTC and 05:30 UTC; it recovered afterwards.
  ...
```

The full report, with the evidence rows and a suggested action for each alert, is in [examples/2026-12-16.md](examples/2026-12-16.md) and [examples/2026-12-16.html](examples/2026-12-16.html). The clean day ([examples/2026-12-15.md](examples/2026-12-15.md)) reports nothing and exits `0`.

The daily total alert is there for one planted failure: from the 11th payout on, the processor takes 2.00 off every payment. No single row is anywhere near the 50.00 per-payout threshold, so only the total can see it. The report separates the 668.33 the payout alerts already explain from the 66.90 nobody has explained yet.

When it runs every hour with `--as-of`, the payout checks wait until the batch is due. [examples/run_2026-12-16_as_of_0800.txt](examples/run_2026-12-16_as_of_0800.txt) shows the 08:00 run: one warning, and the report says the payout checks did not run yet and why.

## Sample data

[scripts/generate_data.py](scripts/generate_data.py) writes a day of data (3 n8n workflows, 3 Make scenarios, 40 partner payouts, and the November commissions of 15 invented programme partners) with eighteen failures planted on purpose, listed in [data/PLANTED_FAILURES.md](data/PLANTED_FAILURES.md). Both days also carry noise that must not alert: a failure completed by a retry, two failures in a row, an execution `waiting` for approval, a scenario edit in the Make log, a failed payment retried, a payout 0.40 short, a 12.50 payout not paid, a partner exactly on the R$ 15.000 level bound, and a subscription cancelled in December whose November commission is still owed. `data/clean_day/` has the same noise and no failures.

The tests check that each planted failure is reported with the right check and severity, that nothing else is reported, and that the clean day is quiet. Because the same code wrote the data and the checks, they also build 60 clean days and 20 planted days from other seeds and expect the same result on each.

## How this was built

1. **Spec first.** [SPEC.md](SPEC.md) set the problem, who reads the report, each check, what is out of scope and the acceptance criteria before any code.
2. **A coding agent implemented it.** I gave the brief: which sources, which checks, what counts as done. Claude Code wrote the spec, the code, the data generator and the tests. The first version took minutes, and the git history shows that.
3. **An adversarial review by a second agent**, with a clean context and the brief to find what a demanding reviewer would reject. It ran the tool on edited copies of the data and checked the Make API documentation. It found real problems: the noise the docs called harmless raised a critical alert on a clean day, a bad config value crashed with the exit code that means "critical alert", the Make input format was invented, and an hourly run as the README then suggested gave 28 false criticals before the payout batch went out.
4. **Reproduce, then fix.** Six of the findings went into [tests/test_review_findings.py](tests/test_review_findings.py) as failing tests in their own commit, before any fix. The next commit fixed them all and changed the Make input to the real API response. [SPEC.md](SPEC.md) section 9 lists each finding and the change.
5. **A real n8n.** A local n8n instance replaced the generated n8n data for one run. It found two false alerts the generated data could not, handled the same way: failing tests first, then the fix (SPEC section 11).
6. **A second review, of the commission check.** Another clean-context agent checked the level table against the live page and then edited the data by hand. Three money errors passed with no alert (an amount ten times base x rate, an inflated base, a line paid twice), the same alerts paged every day from the 10th to the month's end, and a subscription with no partner stopped the whole run. All fixed, with tests in [tests/test_commission_review.py](tests/test_commission_review.py); SPEC section 10 lists each finding and the change.

## What I would do next with access to the real systems

- Do for Make what is now done for n8n: read the scenario logs from the API and keep a real response as a test fixture. The Make format follows the documentation but has not been checked against a live account.
- Point `--n8n-api` at the team's real instance (read-only key), reading the last 24 hours instead of every execution the instance keeps.
- Pull payouts from the internal app's database and the statement from the processor's API instead of CSV exports.
- Send critical alerts to Slack with a link to the failed execution, and keep the daily report as a digest.
- Keep a short history so `slow_run` compares against last week, not just today.
- Confirm the open points in the partner rules with the partnerships team, and read the invoices instead of assuming every monthly charge was paid.
- Run it against a copy of production data for a week and tune the thresholds before anyone gets paged by it.

## About me

I'm Marco Cotas. I work with AI coding agents (Claude Code) and don't write code by hand. Working alone with AI agents, I built AI Work Central, a jobs site for AI training work with a daily Python pipeline over 20+ platforms, running on Cloudflare. At FlopHero (a poker SaaS) I helped build the internal CRM that our AI agents read and write, and caught a gap between it and Stripe.
