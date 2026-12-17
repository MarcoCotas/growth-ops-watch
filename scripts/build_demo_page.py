"""Write docs/index.html (and, with --pdf, docs/one-pager.pdf) from a real run of the watcher.

Every number on the page comes from the alerts the watcher returns on the sample data,
through the same functions the command line uses. Nothing is typed in by hand: change
the data or the rules and the page changes with them.

    python scripts/build_demo_page.py           # docs/index.html
    python scripts/build_demo_page.py --pdf     # also docs/one-pager.pdf and a PNG of it (needs playwright, pymupdf)
"""

from __future__ import annotations

import argparse
import html
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from growth_ops_watch import loaders  # noqa: E402
from growth_ops_watch.engine import infer_date, run_checks, window_for  # noqa: E402
from growth_ops_watch.models import CRITICAL, Alert, format_money  # noqa: E402
from growth_ops_watch.report import headline  # noqa: E402

FEATURED = 3          # commission errors shown in full at the top
EVIDENCE_LINES = 4    # evidence lines shown per featured alert; the full list is in the report
PRINT_EVIDENCE = 3    # fewer in the one-page PDF

# The page and the PDF are read away from this folder (a PDF attachment, GitHub Pages), so links to
# the code point at the public repository. The HTML reports in examples/ sit next to the page and
# stay relative.
REPO = "https://github.com/MarcoCotas/growth-ops-watch"


def blob(path: str) -> str:
    return f"{REPO}/blob/main/{path}"


def tree(path: str) -> str:
    return f"{REPO}/tree/main/{path}"


def lines(n: int) -> str:
    return f"{n} more line{'' if n == 1 else 's'}"


@dataclass
class Run:
    day: date
    alerts: list[Alert]
    ran: list[str]
    levels: tuple
    rules_source: str
    rules_read_on: date
    exit_code: int


def run_watcher(data: Path, config: Path) -> Run:
    cfg = loaders.load_config(config)
    inputs = loaders.load_inputs(data)
    tz = cfg.report["utc_offset"]
    day = infer_date(inputs, tz)
    result = run_checks(inputs, cfg, day, window_for(day, tz))
    pc = cfg.partner_commissions
    return Run(
        day=day,
        alerts=result.alerts,
        ran=result.ran,
        levels=pc["levels"],
        rules_source=pc["rules_source"],
        rules_read_on=pc["rules_read_on"],
        exit_code=1 if any(a.severity == CRITICAL for a in result.alerts) else 0,
    )


def money(amount: Decimal | None, currency: str | None) -> str:
    if amount is None:
        return ""
    return format_money(amount, currency)


def featured(alerts: list[Alert]) -> list[Alert]:
    """The most expensive commission errors: critical partner_commissions alerts with an
    amount, largest first. All in BRL, so they compare without an exchange rate."""
    priced = [a for a in alerts if a.check == "partner_commissions" and a.severity == CRITICAL and a.amount]
    assert all(a.currency == "BRL" for a in priced)
    return sorted(priced, key=lambda a: (-a.amount, a.subject))[:FEATURED]


def title_of(a: Alert) -> str:
    # "partner PARC-05, 2026-11: should have moved up a level" -> "Partner PARC-05 should have moved up a level"
    who, _, what = a.subject.partition(": ")
    who = who.split(",")[0]
    text = f"{who}: {what}" if what else who
    return text[0].upper() + text[1:]


def level_notes(levels) -> str:
    """What a reader comparing the table with the programme page would ask about."""
    notes = [f"Level {levels[0].level} has no bound on the page; {money(levels[0].from_brl, 'BRL')} is ours."]
    for a, b in zip(levels, levels[1:]):
        if a.from_brl == b.from_brl and a.level != levels[0].level:
            notes.append(f"Levels {a.level} and {b.level} both start at {money(a.from_brl, 'BRL')}, as on the page.")
        if a.rate == b.rate:
            notes.append(f"Levels {a.level} and {b.level} pay the same {a.rate * 100:.0f}%; the higher one adds a prize.")
    return " ".join(notes)


CSS = """
:root { --ink: #1c2128; --muted: #5b6573; --line: #dde1e6; --bg: #ffffff; --soft: #f5f6f8;
        --crit: #a4262c; --warn: #8a5a00; --ok: #2f6b3a; }
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body { margin: 0; background: var(--bg); color: var(--ink);
       font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif; }
main { max-width: 920px; margin: 0 auto; padding: 28px 20px 48px; }
.notice { font-size: 13px; color: var(--muted); border-bottom: 1px solid var(--line); padding-bottom: 12px; margin-bottom: 24px; }
.notice strong { color: var(--ink); font-weight: 600; }
.eyebrow { font-size: 13px; letter-spacing: .04em; text-transform: uppercase; color: var(--muted); margin: 0 0 6px; }
h1 { font-size: 30px; line-height: 1.2; margin: 0 0 10px; letter-spacing: -.01em; }
h2 { font-size: 21px; margin: 40px 0 12px; }
h3 { font-size: 18px; margin: 0; line-height: 1.3; }
p { margin: 0 0 12px; }
.lede { font-size: 17px; color: var(--ink); max-width: 46em; }
.stats { display: flex; flex-wrap: wrap; gap: 10px; margin: 18px 0 8px; }
.stat { border: 1px solid var(--line); border-radius: 8px; padding: 10px 14px; min-width: 130px; }
.stat b { display: block; font-size: 22px; line-height: 1.2; }
.stat span { font-size: 13px; color: var(--muted); }
.stat.crit b { color: var(--crit); }
.stat.warn b { color: var(--warn); }
.card { border: 1px solid var(--line); border-left: 4px solid var(--crit); border-radius: 8px; padding: 18px 20px; margin: 14px 0; }
.card-head { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; flex-wrap: wrap; margin-bottom: 8px; }
.amount { font-size: 20px; font-weight: 700; color: var(--crit); white-space: nowrap; }
.rank { font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: .04em; margin-bottom: 4px; }
.label { font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); margin: 14px 0 4px; }
.action { background: var(--soft); border-radius: 6px; padding: 10px 12px; margin: 0; }
pre { background: var(--soft); border-radius: 6px; padding: 10px 12px; margin: 0; overflow-x: auto;
      font: 12px/1.5 ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", monospace; white-space: pre; }
.more { font-size: 13px; color: var(--muted); margin: 6px 0 0; }
table { width: 100%; border-collapse: collapse; font-size: 14px; }
th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); font-weight: 600; }
td.num, th.num { text-align: right; white-space: nowrap; }
.sev { font-size: 12px; font-weight: 700; }
.sev.critical { color: var(--crit); }
.sev.warning { color: var(--warn); }
code { font: 13px ui-monospace, SFMono-Regular, Consolas, monospace; }
.steps { padding-left: 20px; margin: 0; }
.steps li { margin-bottom: 8px; }
.links { display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 10px; padding: 0; list-style: none; }
.links a { display: block; border: 1px solid var(--line); border-radius: 8px; padding: 10px 14px; color: var(--ink); text-decoration: none; height: 100%; }
.links a:hover { border-color: var(--muted); }
.links small { display: block; color: var(--muted); }
a { color: #1f4e8c; }
footer { margin-top: 40px; padding-top: 14px; border-top: 1px solid var(--line); font-size: 13px; color: var(--muted); }
.wide { overflow-x: auto; }
.print-only { display: none; }
@media (max-width: 600px) {
  main { padding: 20px 16px 40px; }
  h1 { font-size: 24px; }
  .card { padding: 14px 14px; }
  .stat { flex: 1 1 40%; min-width: 0; }
  .hide-narrow { display: none; }
}
@page { size: A4; margin: 8mm 10mm; }
@media print {
  body { font-size: 9.5px; line-height: 1.32; }
  main { max-width: none; padding: 0; }
  .notice { font-size: 9px; padding-bottom: 5px; margin-bottom: 8px; }
  .eyebrow { font-size: 8.5px; margin-bottom: 2px; }
  h1 { font-size: 17px; margin-bottom: 4px; }
  h2 { font-size: 12px; margin: 8px 0 3px; }
  h3 { font-size: 11px; }
  .lede { font-size: 10px; margin-bottom: 4px; max-width: none; }
  .stats { margin: 6px 0 2px; gap: 6px; }
  .stat { padding: 3px 8px; min-width: 0; }
  .stat b { font-size: 13px; }
  .stat span { font-size: 8.5px; }
  .card { padding: 5px 10px; margin: 5px 0; break-inside: avoid; }
  .card-head { margin-bottom: 2px; }
  .card p { margin-bottom: 2px; }
  .amount { font-size: 12px; }
  .rank { font-size: 8px; margin-bottom: 1px; }
  .label { display: none; }
  pre { margin-top: 3px; }
  .action { padding: 2px 6px; margin-top: 3px; }
  .action::before { content: "Action: "; font-weight: 600; }
  pre { font-size: 7.2px; line-height: 1.32; padding: 3px 6px; white-space: pre-wrap; word-break: break-all; }
  .more { font-size: 8px; margin-top: 2px; }
  table { font-size: 8.5px; }
  th, td { padding: 1.5px 5px; }
  th { font-size: 7.5px; }
  .sev { font-size: 8px; }
  code { font-size: 8.5px; }
  .steps { padding-left: 14px; }
  .steps li { margin-bottom: 1px; }
  .links { display: block; margin: 0; }
  .links li { display: inline; }
  .links li + li::before { content: " \\00b7  "; color: var(--muted); }
  .lower { display: grid; grid-template-columns: 1.35fr 1fr; gap: 14px; }
  .lower code { font-size: 7.5px; }
  .levels-across td, .levels-across th { padding: 1.5px 3px; }
  .links a { display: inline; border: 0; padding: 0; color: #1f4e8c; }
  .links small { display: none; }
  footer { margin-top: 5px; padding-top: 3px; font-size: 8px; }
  .screen-only { display: none; }
  .hide-narrow { display: none; }
  span.print-only { display: inline; }
  table.print-only { display: table; }
  pre .extra { display: none; }
  .levels-across th { width: 6%; }
}
"""


def render(run: Run, for_pdf: bool = False) -> str:
    """The page. for_pdf: the PDF travels on its own, so the full report is linked on GitHub too
    (its Markdown copy, which GitHub shows formatted) instead of next to the page."""
    e = html.escape
    alerts = run.alerts
    top = featured(alerts)
    rest = [a for a in alerts if a not in top]
    crit = sum(a.severity == CRITICAL for a in alerts)
    warn = len(alerts) - crit
    commission_alerts = [a for a in alerts if a.check == "partner_commissions"]
    brl_at_stake = sum((a.amount for a in commission_alerts if a.amount), Decimal("0"))
    day = run.day.isoformat()
    report = blob(f"examples/{day}.md") if for_pdf else f"../examples/{day}.html"
    period = top[0].subject.split(", ")[1].split(":")[0] if top else ""
    month = date.fromisoformat(period + "-01").strftime("%B %Y") if period else ""

    out = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<link rel="icon" href="data:,">',
        f"<title>growth-ops-watch: morning report for {run.day.isoformat()}</title>",
        f"<style>{CSS}</style></head><body><main>",
        '<p class="notice"><strong>Built as a work sample for the JoomPulse growth team.</strong> '
        "All data is invented: partners, coupons, subscriptions, payouts and amounts. Only the partner level "
        f'table comes from the programme\'s public page, read on {run.rules_read_on.isoformat()}.</p>',
        f'<p class="eyebrow">growth-ops-watch &middot; morning report &middot; {run.day.isoformat()} (sample day)</p>',
        f"<h1>The {len(top)} costliest commission errors in the {e(month)} partner payouts: "
        f"{e(money(sum((a.amount for a in top), Decimal('0')), 'BRL'))}</h1>",
        '<p class="lede">The watcher checked last month\'s partner commissions against the programme\'s level '
        "table, plus a day of n8n and Make runs and partner payouts. These are the most expensive commission "
        "errors it found, each with the rows that prove it and what to do. Every number below is the "
        "watcher's own output on the sample data.</p>",
        '<div class="stats">',
        f'<div class="stat crit"><b>{crit}</b><span>critical alerts</span></div>',
        f'<div class="stat warn"><b>{warn}</b><span>warnings</span></div>',
        f'<div class="stat"><b>{len(commission_alerts)}</b><span>commission alerts</span></div>',
        f'<div class="stat"><b>{e(money(brl_at_stake, "BRL"))}</b><span>commission paid wrong or not paid</span></div>',
        "</div>",
    ]

    for i, a in enumerate(top, start=1):
        # The rules note closes every commission alert's evidence; it is not a source row, so it is not
        # shown in the card (the level table below names the source) nor counted in "more lines".
        ev = [line for line in a.evidence if not line.startswith("(Rules as read from ")]
        shown = ev[:EVIDENCE_LINES]
        # Lines past PRINT_EVIDENCE carry their own line break, so hiding them in print leaves no blank line.
        pre = "".join(
            e(line) if n == 0 else
            "\n" + e(line) if n < PRINT_EVIDENCE else
            f'<span class="extra">\n{e(line)}</span>'
            for n, line in enumerate(shown)
        )
        more_screen = len(ev) - len(shown)
        more_print = len(ev) - min(len(ev), PRINT_EVIDENCE)
        out += [
            f'<section class="card" id="top{i}">',
            f'<div class="rank">{i} of {len(top)} &middot; critical &middot; <code>{e(a.check)}</code></div>',
            '<div class="card-head">',
            f"<h3>{e(title_of(a))}</h3>",
            f'<span class="amount">{e(money(a.amount, a.currency))}</span>',
            "</div>",
            f"<p>{e(a.summary)}</p>",
            '<p class="label">Evidence</p>',
            f"<pre>{pre}</pre>",
        ]
        if more_screen or more_print:
            out.append(
                '<p class="more">'
                + (f'<span class="screen-only">{lines(more_screen)} in the '
                   f'<a href="{report}">full report</a>.</span>' if more_screen else "")
                + (f'<span class="print-only">{lines(more_print)} in the full report, '
                   f"examples/{run.day.isoformat()}.html.</span>" if more_print else "")
                + "</p>"
            )
        out += [
            '<p class="label">Action</p>',
            f'<p class="action">{e(a.action)}</p>',
            "</section>",
        ]

    out += [
        '<div class="lower"><div>',
        f"<h2>Also in this morning's report ({len(rest)})</h2>",
        '<div class="wide"><table><tr><th>Severity</th><th class="hide-narrow">Check</th><th>About</th>'
        '<th class="num">At stake</th></tr>',
    ]
    for a in rest:
        out.append(
            f'<tr><td class="sev {a.severity}">{a.severity.upper()}</td>'
            f'<td class="hide-narrow"><code>{e(a.check)}</code></td><td>{e(a.subject)}</td>'
            f'<td class="num">{e(money(a.amount, a.currency)) or "&ndash;"}</td></tr>'
        )
    out += [
        "</table></div>",
        '<p class="more">The flow names (Shopee, Mercado Livre, marketplace stock) and the USD payouts are a '
        "generic example of a growth team's automations, not JoomPulse's own systems. USD payouts and BRL "
        "commissions are not ranked together; alerts about runs have no amount.</p>",
    ]

    out += [
        "</div><div>",
        "<h2>The level table it checks against</h2>",
        f'<p>From <a href="{e(run.rules_source)}">{e(run.rules_source)}</a>, read on '
        f'{run.rules_read_on.isoformat()}. Where the page is open to more than one reading, the check takes the one '
        'that accuses less, or the most literal one; each choice and why is listed in '
        f'<a href="{blob("docs/joompulse-partner-rules.md")}">the transcription</a>.</p>',
        '<div class="wide screen-only"><table><tr><th>Level</th><th class="num">Revenue generated from</th><th class="num">Commission</th></tr>',
    ]
    for lv in run.levels:
        out.append(
            f'<tr><td>{lv.level}</td><td class="num">{e(money(lv.from_brl, "BRL"))}</td>'
            f'<td class="num">{lv.rate * 100:.0f}%</td></tr>'
        )
    out += [
        "</table></div>",
        # The same table across the page, for the one-page PDF.
        '<table class="print-only levels-across"><tr><th>Level</th>'
        + "".join(f'<td class="num">{lv.level}</td>' for lv in run.levels)
        + '</tr><tr><th>From</th>'
        + "".join(f'<td class="num">{e(money(lv.from_brl, "BRL")).replace(",00", "")}</td>' for lv in run.levels)
        + '</tr><tr><th>Rate</th>'
        + "".join(f'<td class="num">{lv.rate * 100:.0f}%</td>' for lv in run.levels)
        + "</tr></table>",
        f'<p class="more">{e(level_notes(run.levels))}</p>',
        "<h2>How it works</h2>",
        '<ol class="steps">',
        "<li><strong>Reads the exports.</strong> n8n executions (from the API or a file), Make scenario logs, "
        "the payouts the app calculated, the processor statement, the subscriptions export and the commission lines paid.</li>",
        f"<li><strong>Runs {len(run.ran)} checks.</strong> Failing or silent flows, slow runs, payouts paid twice or "
        "not at all, daily totals that do not add up, and commissions against the level table: wrong level, missed "
        "level-up, an amount that is not base x rate, a base that is not the charge, a line paid twice, commission on a "
        "cancelled subscription, a coupon on two partners or on none, commission not paid.</li>",
        "<li><strong>Writes the morning report.</strong> One alert per problem, with the source rows behind it and a "
        "suggested action. Exit code 1 on anything critical, so a scheduler or n8n can page someone.</li>",
        "<li><strong>Stays quiet on noise.</strong> A partner exactly on a level bound, a subscription cancelled after "
        "its last charge, a failure fixed by a retry: the tests check that none of these alert.</li>",
        "</ol>",
        "<h2>Read the code</h2>",
        '<ul class="links">',
        f'<li><a href="{blob("SPEC.md")}">SPEC.md<small>Problem, every check, acceptance criteria</small></a></li>',
        f'<li><a href="{blob("growth_ops_watch/checks.py")}">checks.py<small>The checks, commissions included</small></a></li>',
        f'<li><a href="{tree("tests")}">tests/<small>Planted failures, level bounds, clean days</small></a></li>',
        f'<li><a href="{report}">Full report<small>All {len(alerts)} alerts with every evidence row</small></a></li>',
        f'<li><a href="{blob("docs/joompulse-partner-rules.md")}">Partner rules<small>Transcription and the readings chosen</small></a></li>',
        f'<li><a href="{blob("README.md")}">README<small>How to run it, and a live n8n run</small></a></li>',
        "</ul>",
        "</div></div>",
        "<footer>",
        f"Generated by <code>scripts/build_demo_page.py</code> from the watcher's run on <code>data/</code> "
        f"for {run.day.isoformat()} ({e(headline(alerts).rstrip('.'))}, exit code {run.exit_code}). "
        "All data is invented except the level table.",
        "</footer>",
        "</main></body></html>",
    ]
    return "\n".join(out) + "\n"


def write_pdf(page_html: str, pdf_path: Path, png_path: Path) -> int:
    from playwright.sync_api import sync_playwright
    import fitz  # PyMuPDF

    # set_content, not a file:// URL: a relative link left on the page would point at this disk.
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content(page_html, wait_until="load")
        page.emulate_media(media="print")
        page.pdf(path=str(pdf_path), format="A4", print_background=True, prefer_css_page_size=True)
        browser.close()
    doc = fitz.open(pdf_path)
    pages = doc.page_count
    png_path.parent.mkdir(parents=True, exist_ok=True)
    doc[0].get_pixmap(dpi=110).save(png_path)
    doc.close()
    return pages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--data", default=str(ROOT / "data"))
    parser.add_argument("--config", default=str(ROOT / "config.toml"))
    parser.add_argument("--out", default=str(ROOT / "docs" / "index.html"))
    parser.add_argument("--pdf", action="store_true", help="also write docs/one-pager.pdf and docs/capturas/one-pager.png")
    args = parser.parse_args(argv)

    run = run_watcher(Path(args.data), Path(args.config))
    out = Path(args.out)
    out.write_text(render(run), encoding="utf-8", newline="\n")
    print(f"Wrote {out} ({len(run.alerts)} alerts, exit code {run.exit_code})")
    if args.pdf:
        pdf = out.with_name("one-pager.pdf")
        png = out.parent / "capturas" / "one-pager.png"
        pages = write_pdf(render(run, for_pdf=True), pdf, png)
        print(f"Wrote {pdf} ({pages} page{'' if pages == 1 else 's'}) and {png}")
        if pages != 1:
            print("one-pager.pdf is longer than one page", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
