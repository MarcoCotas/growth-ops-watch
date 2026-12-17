# Where this export comes from

A real n8n 2.50.15, run on one laptop on 2026-12-17 and reachable only from it (127.0.0.1). It ran with the settings in `scripts/n8n_local/start_n8n.py` (started by hand with those environment variables; the script came out of this run) and was set up with `scripts/n8n_local/setup_n8n.py`, then stopped after the export.

- `n8n_executions.json`: every execution, read with `python -m growth_ops_watch.n8n_api --limit 25` at 11:21:29 UTC. The API returned 3 pages (25, 25, 12) linked by `nextCursor`; the file joins them as one response, unchanged otherwise. 62 executions: 38 success, 24 error.
- `n8n_workflows.json`: the four workflows as `GET /api/v1/workflows` returned them, trimmed to id, name, active, dates, nodes, connections and settings.

Neither file holds the API key or the owner's login.

What is real and what is staged:

- Real: n8n itself, its scheduler, the executions it recorded, their statuses, start and stop times, and the API responses.
- Staged on purpose: the four workflows were written for this demo. `Coupon attribution sync` calls a local port where nothing listens, so it fails every run. `Commission statement build` waits 30 s instead of 2 s on every fifth minute. `Partner signups to CRM` was switched off at 11:10:06 UTC with `setup_n8n.py switch-off`. `Partner level digest` runs hourly and stays healthy.
- Invented: the workflow names and the values inside them (partner and coupon codes). They are not JoomPulse's flows.
