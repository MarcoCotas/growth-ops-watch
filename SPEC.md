# growth-ops-watch: specification

Status: written before any code, then revised after an adversarial review of the first version (section 9 lists what changed and why). Section 10, the partner commission check, was added on 2026-12-17. The tests in `tests/` are the acceptance criteria in sections 8 and 10.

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
| `subscriptions.json` | Billing export (added 2026-12-17, section 10) | `{"exported_at": ..., "subscriptions": [...]}`, each with `subscription_id, partner_id, coupon, customer_id, plan, monthly_amount_brl, status (active or cancelled), started_on, cancelled_on` |
| `partner_commissions_paid.csv` | Commission payouts to partners (added 2026-12-17, section 10) | `payout_id, partner_id, period (YYYY-MM), subscription_id, base_brl, level, rate, amount_brl, paid_at`, one line per subscription per month |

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
| `slow_run` | A run took much longer than that flow usually does | > 3 x median duration, with at least 5 finished runs to compute the median; runs under 10 s are never slow | Warning |
| `duplicate_payout` | The same payout was paid more than once by the processor | any | Critical |
| `payout_unmatched` | Calculated and not paid, paid and not calculated, paid a different amount, or paid to a different partner | amount (or difference) above 50.00 | Critical above 1,000.00, warning below; a different partner is always critical |
| `daily_total_mismatch` | The day's totals disagree, per currency, and the per-payout alerts do not explain the gap | more than 50.00 not explained | Critical when more than 50.00 is unexplained; warning when the alerts above explain the gap; silent when only small noise is left |
| `partner_commissions` (added 2026-12-17) | Last month's partner commissions do not follow the JoomPulse partner programme rules | see section 10 | Critical |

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

- Calling the Make or processor APIs directly. The loaders read exports. (n8n can be read from its API since 2026-12-17, section 11.)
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

## 10. Partner commissions (added 2026-12-17)

### Why

JoomPulse pays its partners (creators, communities, agencies that bring in sellers) a recurring commission on every active subscription, at a rate that rises with the revenue the partner has brought in: 20% at the start, up to 50%. The partner sees on a dashboard who subscribed with their coupon, how much it earned, when it lands and how far they are from the next level. So the partner can check every number. A wrong level or a missing month is found by the partner first unless something finds it before.

### Rules

The rules come from the public page https://br.joompulse.com/jp-programa-parceiros/, read on 2026-12-17 and transcribed word for word in [docs/joompulse-partner-rules.md](docs/joompulse-partner-rules.md). The level table lives in `config.toml` under `[partner_commissions]`, with the URL and the date it was read; every alert repeats them in its evidence. A test fails if the config and the transcription disagree.

| Level | Reached at revenue (BRL) | Rate |
|---|---|---|
| 1 | 0 | 20% |
| 2 | 6,000 | 20% (adds a prize only) |
| 3 | 6,000 | 25% |
| 4 | 15,000 | 30% |
| 5 | 40,000 | 35% |
| 6 | 100,000 | 40% |
| 7 | 250,000 | 45% |
| 8 | 500,000 | 50% |
| 9 | 1,000,000 | 50% (adds a prize only) |

Where the page is ambiguous, the check uses the reading under which it accuses less, or, where neither reading clearly accuses less, the most literal one (points D and F). Each is listed with the reason in section 5 of the rules document. In short:

- Revenue is what the partner's subscribers paid, added up since they joined. Levels never go down.
- A level is reached at its lower bound. Revenue exactly on a bound (the page's ranges meet there) accepts the level on either side and never alerts; money owed is computed at the lower rate.
- The rate of the level reached before a month starts applies to that whole month.
- A subscription earns commission for a month in which it was charged: monthly, on its start day (the last day in shorter months), never on or after the cancellation date. This is the literal reading: a customer charged on 7 October who cancels on 5 November earns no November commission, though "a subscriber for part of November" would accuse less.
- A coupon belongs to one partner.
- The page gives no payment date. Assumed: month M is paid by day 10 of month M+1 (`checks_from_day`).

### What it catches

On day D (from `checks_from_day` on, once a day after `checks_after`), for the month before D's month, per partner:

| Alert | Rule |
|---|---|
| Paid twice for the same subscription | More than one line for one (partner, month, subscription); the extra lines are the amount |
| Commission on a subscription that paid nothing | A line for a subscription with no charge that month (cancelled before it, started after it, not in the export, or another partner's) |
| Amount does not match base x rate | A line's amount is not its own base times its own rate, by more than `tolerance_brl` |
| Base does not match the charge | A line's base is not what the subscription was charged that month (monthly price x charges in the month) |
| Wrong level applied | A line's rate is above every rate the revenue allows, or between them and not the rate of any level |
| Should have moved up a level | A line's rate is below the rate of the level reached before the month; asks to check the prize of every level crossed |
| Level recorded wrong (warning) | The rate is right but the level label is not one the revenue allows; no money is wrong |
| Coupon on two partners | Subscriptions of two partners carry the same coupon. Those subscriptions are not judged further until it is settled |
| Coupon with no partner | A subscription carries a coupon but no partner; no one earns its commission or its revenue |
| Commission not paid | A subscription charged that month has no line; owed above `tolerance_brl` (0.05). Points at lines for the same subscription filed under another month |

The steps are measured one from the other (line, arithmetic, base, rate), so a centavo is never counted by two alerts. All are critical except the level label: each one is money a partner will see on their dashboard. Amounts are BRL, rounded half up to the centavo per line.

An error already reported critical on an earlier day is reported as a warning ("Still open, first reported on ...") on the days after, from `partner_commissions_seen.json` in the output folder, so it pages once. A rerun of the same day or a changed amount pages again; `--no-memory` turns this off.

### Out of scope

Refunds, chargebacks, failed charges (the export has no invoices, so every monthly charge is taken as paid), prizes other than naming the one due, minimum payouts, and checking that the payout was actually sent (the processor statement covers USD payouts only).

### Acceptance criteria (added 2026-12-17)

11. Each of the eight planted commission failures is reported once, critical, and nothing else from this check; the clean day stays at zero alerts. Planted and clean days from other seeds behave the same.
12. Every level bound is tested on both sides, including revenue exactly on a bound.
13. Each alert type is tested on hand-written input, together with the case just inside the rule that must stay quiet.
14. The check does not run before `checks_from_day` or before `checks_after`, and says why.
15. Missing or malformed subscription or commission files, and a bad level table, exit `2`.
16. The level table in `config.toml` matches the transcription in `docs/joompulse-partner-rules.md`.
17. An amount that is not base x rate, a base that is not the charge and a line paid twice are each caught on hand-written input and on an edited copy of the clean day.
18. A commission error pages once: on a later day it is a warning; on the same day, or with a changed amount, it is critical.

### Changes after the second review (2026-12-17)

A second adversarial review, in a clean context, confirmed the level table against the live page (zero differences) and then edited copies of the data. Tests in `tests/test_commission_review.py`.

| Finding | Change |
|---|---|
| An amount ten times base x rate, with the right level and rate, passed with no alert | "Amount does not match base x rate", critical |
| A base of 3,000.00 on a 150.00 monthly subscription passed with no alert | "Base does not match the charge", critical |
| The same line twice passed with no alert | "Paid twice for the same subscription", critical |
| The same five critical alerts every day from the 10th to the month's end | Paged once; a warning on later days |
| A right rate under a wrong level label gave a critical alert of R$ 0.00; a rate of 30 was read as 3000% | The level is judged by the rate, the label alone is a warning; a rate above 1 exits `2` |
| A coupon with no partner stopped the whole run with exit `2` | Read, and reported as its own critical alert |
| The docs said every reading accuses least; points D and F are literal | Docs now say "accuses less, or the most literal one" and name D and F |
| The demo page counted the rules note as an evidence row | Not counted |
| "The level X prize is due" named only the first level crossed and assumed it was not given | "Check that the prize(s) of levels ... were given", every level crossed |

## 11. Reading n8n from its API (added 2026-12-17)

**Why.** The n8n format was taken from the documentation and the source. A live instance is the only way to know the watcher reads what n8n really returns.

**How.** `--n8n-api` calls `GET {N8N_URL}/api/v1/executions?limit=100` with the `X-N8N-API-KEY` header and passes `nextCursor` back as `cursor` until it is null. The pages are joined into one payload of the same shape as a single response, so the loader and the checks are unchanged. `N8N_URL` and `N8N_API_KEY` come from the environment or a `.env` file ignored by git. The key goes only into the request header; error messages show the URL without its query and never the headers. `--n8n-only` reads no other input and runs only `consecutive_failures`, `missing_runs` and `slow_run` on the n8n flows; the money checks are listed as not run, with the reason. `--since` starts the window at a given time instead of midnight, for an instance that did not exist earlier that day. With `--n8n-api` and no `--as-of`, the window ends at the current time when the day checked is today, since a live read cannot see the rest of the day.

**Failure handling.** Unreachable instance, an HTTP error, a body that is not JSON, a page without a `data` list, a `nextCursor` that does not move, or the same execution on two pages: exit `2` with the reason.

**Changes found by the live run.**

| Finding | Change |
|---|---|
| A 0.5 s run on a flow whose median is 0.1 s was reported as slow | `slow_run` ignores runs under `min_seconds` (10 by default) |
| A five-minute gap was printed as "0.1 h" | Gaps under an hour are printed in minutes |

**Acceptance criteria.**

17. Every page is read: a fake API that pages like n8n returns all executions in order, and the cursor is passed back each time.
18. An unreachable instance exits `2`, and the key appears in no output.
19. The real export in `data/n8n_real/` (62 executions from n8n 2.50.15) is read unchanged, and the watcher reports exactly the three staged failures: 24 failures in a row, the switched-off workflow, and five slow runs.
