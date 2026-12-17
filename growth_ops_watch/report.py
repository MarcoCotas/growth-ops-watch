"""Write the daily report as Markdown and as a plain HTML page."""

from __future__ import annotations

import html
from collections import Counter
from datetime import date
from pathlib import Path

from .checks import Window
from .models import CRITICAL, WARNING, Alert


def _counts(alerts: list[Alert]) -> tuple[int, int]:
    c = Counter(a.severity for a in alerts)
    return c[CRITICAL], c[WARNING]


def headline(alerts: list[Alert]) -> str:
    crit, warn = _counts(alerts)
    if not alerts:
        return "All clear: no alerts."
    return f"{crit} critical, {warn} warning{'' if warn == 1 else 's'}."


def coverage(ran: list[str], skipped: list[tuple[str, str]]) -> list[str]:
    """Which checks ran and which did not, so "no alerts" is never read as more than it is."""
    lines = [f"Checks run: {', '.join(ran) if ran else 'none'}"]
    lines += [f"Not run: {check}, {why}" for check, why in skipped]
    return lines


def _all_clear(ran: list[str], skipped: list[tuple[str, str]]) -> str:
    if skipped:
        return "No alerts from the checks that ran. Some checks did not run (listed above)."
    return "No alerts from any check: every flow ran on schedule and the payouts agree within the limits in config.toml."


def to_markdown(
    day: date, window: Window, alerts: list[Alert], sources: list[str],
    ran: list[str], skipped: list[tuple[str, str]],
) -> str:
    lines = [
        f"# growth-ops-watch report for {day.isoformat()}",
        "",
        f"Window checked: {window.start.isoformat()} to {window.end.isoformat()} (times in alerts are UTC)  ",
        f"Sources read: {', '.join(sources)}  ",
        *(f"{line}  " for line in coverage(ran, skipped)),
        "",
        f"**{headline(alerts)}**",
        "",
    ]
    if not alerts:
        lines.append(_all_clear(ran, skipped))
        return "\n".join(lines) + "\n"
    lines += ["| # | Severity | Check | About |", "|---|---|---|---|"]
    for i, a in enumerate(alerts, start=1):
        lines.append(f"| {i} | {a.severity.upper()} | `{a.check}` | {a.subject} |")
    lines.append("")
    for i, a in enumerate(alerts, start=1):
        lines += [
            f"## {i}. [{a.severity.upper()}] {a.check}: {a.subject}",
            "",
            a.summary,
            "",
            f"**Suggested action:** {a.action}",
            "",
            "Evidence:",
            "",
            "```",
            *a.evidence,
            "```",
            "",
        ]
    return "\n".join(lines)


_CSS = """
body { font-family: system-ui, sans-serif; max-width: 960px; margin: 2rem auto; padding: 0 1rem; color: #1a1a1a; }
h1 { font-size: 1.4rem; }
.meta { color: #555; font-size: .9rem; }
.headline { font-size: 1.1rem; font-weight: 600; margin: 1rem 0; }
table { border-collapse: collapse; width: 100%; margin-bottom: 2rem; }
th, td { text-align: left; padding: .4rem .6rem; border-bottom: 1px solid #ddd; vertical-align: top; }
.alert { border-left: 4px solid #999; padding: .5rem 1rem; margin: 1.2rem 0; background: #fafafa; }
.alert.critical { border-color: #b3261e; }
.alert.warning { border-color: #b26a00; }
.sev { font-weight: 700; font-size: .8rem; letter-spacing: .04em; }
.critical .sev, td.critical { color: #b3261e; }
.warning .sev, td.warning { color: #b26a00; }
pre { background: #f0f0f0; padding: .6rem; overflow-x: auto; font-size: .8rem; }
"""


def to_html(
    day: date, window: Window, alerts: list[Alert], sources: list[str],
    ran: list[str], skipped: list[tuple[str, str]],
) -> str:
    e = html.escape
    parts = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f"<title>growth-ops-watch {day.isoformat()}</title>",
        f"<style>{_CSS}</style></head><body>",
        f"<h1>growth-ops-watch report for {day.isoformat()}</h1>",
        f'<p class="meta">Window checked: {e(window.start.isoformat())} to {e(window.end.isoformat())} '
        f"(times in alerts are UTC)<br>Sources read: {e(', '.join(sources))}<br>"
        + "<br>".join(e(line) for line in coverage(ran, skipped))
        + "</p>",
        f'<p class="headline">{e(headline(alerts))}</p>',
    ]
    if not alerts:
        parts.append(f"<p>{e(_all_clear(ran, skipped))}</p>")
    else:
        parts.append("<table><tr><th>#</th><th>Severity</th><th>Check</th><th>About</th></tr>")
        for i, a in enumerate(alerts, start=1):
            parts.append(
                f'<tr><td><a href="#a{i}">{i}</a></td><td class="{a.severity}">{a.severity.upper()}</td>'
                f"<td><code>{e(a.check)}</code></td><td>{e(a.subject)}</td></tr>"
            )
        parts.append("</table>")
        for i, a in enumerate(alerts, start=1):
            parts.append(
                f'<div class="alert {a.severity}" id="a{i}">'
                f'<div class="sev">{a.severity.upper()} &middot; {e(a.check)}</div>'
                f"<h2>{i}. {e(a.subject)}</h2>"
                f"<p>{e(a.summary)}</p>"
                f"<p><strong>Suggested action:</strong> {e(a.action)}</p>"
                f"<p>Evidence:</p><pre>{e(chr(10).join(a.evidence))}</pre></div>"
            )
    parts.append("</body></html>")
    return "\n".join(parts) + "\n"


def write_reports(
    out_dir: Path, day: date, window: Window, alerts: list[Alert], sources: list[str],
    ran: list[str], skipped: list[tuple[str, str]],
) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / f"{day.isoformat()}.md"
    html_path = out_dir / f"{day.isoformat()}.html"
    md_path.write_text(to_markdown(day, window, alerts, sources, ran, skipped), encoding="utf-8", newline="\n")
    html_path.write_text(to_html(day, window, alerts, sources, ran, skipped), encoding="utf-8", newline="\n")
    return md_path, html_path
