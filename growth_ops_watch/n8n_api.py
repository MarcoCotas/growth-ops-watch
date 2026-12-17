"""Read executions straight from an n8n instance through its public REST API.

GET {N8N_URL}/api/v1/executions with the header X-N8N-API-KEY returns one page of
executions and a `nextCursor`. This module follows the cursor until it is null and
returns every page as one payload in the same shape as a single API response, so
the file loader and the checks do not change.

The key is read from the environment or from a local .env file (ignored by git).
It is sent only in the request header and never printed, logged or written to disk.

Run as a module to save an export:
    python -m growth_ops_watch.n8n_api --out data/n8n_real/n8n_executions.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from .models import InputError

ENV_URL = "N8N_URL"
ENV_KEY = "N8N_API_KEY"
PAGE_LIMIT = 100   # the most n8n's public API accepts per page
MAX_PAGES = 10_000  # a cursor that never ends is a bug on one side or the other, not a big day


def read_env_file(path: Path) -> dict[str, str]:
    """Parse a simple KEY=value .env file. Missing file: empty dict."""
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def settings(env_file: Path = Path(".env")) -> tuple[str, str]:
    """Return (base URL, API key). The environment wins over the .env file."""
    file_values = read_env_file(env_file)
    url = os.environ.get(ENV_URL) or file_values.get(ENV_URL) or ""
    key = os.environ.get(ENV_KEY) or file_values.get(ENV_KEY) or ""
    if not url or not key:
        missing = [name for name, v in ((ENV_URL, url), (ENV_KEY, key)) if not v]
        raise InputError(
            f"n8n API: {' and '.join(missing)} not set. Put them in {env_file} or in the environment "
            "(see .env.example)."
        )
    return url.rstrip("/"), key


def _http_get(url: str, api_key: str, timeout: float = 30.0) -> dict:
    request = urllib.request.Request(url, headers={"X-N8N-API-KEY": api_key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        # The status and n8n's message only; the request headers (with the key) are never shown.
        detail = exc.read().decode("utf-8", "replace")[:200]
        raise InputError(f"n8n API answered HTTP {exc.code} for {_safe(url)}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise InputError(f"n8n API not reachable at {_safe(url)}: {exc}") from None
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise InputError(f"n8n API returned something that is not JSON from {_safe(url)}: {exc}") from None


def _safe(url: str) -> str:
    """The URL without its query string (the cursor is long and says nothing useful)."""
    return url.split("?", 1)[0]


def fetch_executions(
    base_url: str,
    api_key: str,
    *,
    limit: int = PAGE_LIMIT,
    get: Callable[[str, str], dict] | None = None,
) -> tuple[dict, int]:
    """Fetch every page of GET /api/v1/executions.

    Returns (payload, pages): payload has the API's shape, {"data": [...], "nextCursor": None},
    with the executions of all pages in the order the API gave them.
    """
    get = get or _http_get
    if not 1 <= limit <= PAGE_LIMIT:
        raise ValueError(f"limit must be between 1 and {PAGE_LIMIT}")
    items: list = []
    seen_ids: set = set()
    cursor = None
    pages = 0
    while True:
        query = {"limit": str(limit)}
        if cursor:
            query["cursor"] = cursor
        page = get(f"{base_url}/api/v1/executions?{urllib.parse.urlencode(query)}", api_key)
        pages += 1
        data = page.get("data") if isinstance(page, dict) else None
        if not isinstance(data, list):
            raise InputError(f"n8n API page {pages}: expected an object with a 'data' list")
        for item in data:
            ex_id = item.get("id") if isinstance(item, dict) else None
            if ex_id is not None and ex_id in seen_ids:
                raise InputError(f"n8n API page {pages}: execution {ex_id} came twice; the pages overlap")
            seen_ids.add(ex_id)
            items.append(item)
        next_cursor = page.get("nextCursor")
        if not next_cursor:
            break
        if next_cursor == cursor:
            raise InputError(f"n8n API page {pages}: nextCursor did not move; stopping instead of looping")
        if pages >= MAX_PAGES:
            raise InputError(f"n8n API: still a nextCursor after {MAX_PAGES} pages; stopping")
        cursor = next_cursor
    return {"data": items, "nextCursor": None}, pages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="growth_ops_watch.n8n_api",
        description="Save every execution from an n8n instance's public API to a JSON file.",
    )
    parser.add_argument("--out", required=True, help="file to write, e.g. data/n8n_real/n8n_executions.json")
    parser.add_argument("--env-file", default=".env", help="where N8N_URL and N8N_API_KEY live (default: .env)")
    parser.add_argument("--limit", type=int, default=PAGE_LIMIT, help=f"executions per page, 1 to {PAGE_LIMIT}")
    args = parser.parse_args(argv)
    try:
        base_url, key = settings(Path(args.env_file))
        payload, pages = fetch_executions(base_url, key, limit=args.limit)
    except (InputError, ValueError) as exc:
        print(f"growth_ops_watch.n8n_api: {exc}", file=sys.stderr)
        return 2
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    print(f"Read {len(payload['data'])} executions in {pages} page{'' if pages == 1 else 's'} of up to {args.limit} from {base_url} "
          f"at {fetched_at}. Wrote {out}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
