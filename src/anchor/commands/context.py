"""Context export command — outputs markdown for piping to file or AI."""

from datetime import date, timedelta
from pathlib import Path

import click

from anchor.models import urgency_ratio, days_until, next_occurrence
from anchor.storage import (
    load_deadlines, load_recurring, load_config, load_projects, DAILY_LOG_DIR,
)

console_output = []


def _line(text: str = ""):
    console_output.append(text)


@click.command("context")
def export_context():
    """Export full state as markdown. Pipe to file: anchor context > state.md"""
    console_output.clear()
    cfg = load_config()
    deadlines = load_deadlines()
    today = date.today()
    from datetime import datetime
    now = datetime.now()

    _line(f"# Anchor Context Export")
    _line(f"Generated: {now.isoformat(timespec='minutes')} | Timezone: {cfg.get('timezone', 'UTC')}")
    _line()

    # Active Deadlines
    active = [d for d in deadlines if d.get("status") != "done"]
    active.sort(key=lambda d: d.get("due") or "9999-99-99")

    _line("## Active Deadlines")
    _line("| Task | Due | Status | Hours Left | Tag |")
    _line("|------|-----|--------|------------|-----|")
    for d in active:
        hrs_left = max(d.get("hours_est", 2) - d.get("hours_done", 0), 0)
        due_str = d.get("due") or "rolling"
        _line(f"| {d['name']} | {due_str} | {d.get('status', 'pending')} | {hrs_left:.1f}h | {d.get('tag', '')} |")
    _line()

    # Slipped Items
    slipped = [d for d in deadlines if d.get("slip_log")]
    if slipped:
        _line("## Slipped Items")
        _line("| Task | Original Due | New Due | Reason |")
        _line("|------|-------------|---------|--------|")
        for d in slipped:
            for slip in d.get("slip_log", []):
                _line(
                    f"| {d['name']} | {slip.get('from', '?')} | "
                    f"{slip.get('to', '?')} | {slip.get('reason', '')} |"
                )
        _line()

    # Completed (last 14 days)
    cutoff = (today - timedelta(days=14)).isoformat()
    completed = [
        d for d in deadlines
        if d.get("status") == "done" and (d.get("done_date") or "") >= cutoff
    ]
    if completed:
        _line("## Completed (Last 14 Days)")
        for d in completed:
            _line(f"- {d['name']} (done {d.get('done_date', '?')})")
        _line()

    # Recurring Deadlines
    recurring = load_recurring()
    if recurring:
        _line("## Recurring Deadlines")
        _line("| Name | Frequency | Day/Time | Tag | No Late | Next |")
        _line("|------|-----------|----------|-----|---------|------|")
        for rec in recurring:
            freq = rec.get("frequency", "weekly")
            day_time = rec.get("day", "-") + " " + rec.get("time", "")
            if freq == "daily":
                day_time = "daily " + rec.get("time", "")
            no_late = "YES" if rec.get("no_late") else ""
            occ = next_occurrence(rec)
            _line(
                f"| {rec['name']} | {freq} | {day_time.strip()} | "
                f"{rec.get('tag', '')} | {no_late} | {occ.strftime('%a %I:%M%p')} |"
            )
        _line()

    # Projects
    projects = load_projects()
    if projects:
        _line("## Projects")
        for p in projects:
            _line(f"- **{p.get('name', '?')}**: {p.get('status', '?')}")
            if p.get("next_action"):
                _line(f"  Next: {p['next_action']}")
        _line()

    # Config
    _line("## Config")
    start = cfg["work_hours"]["start"]
    end = cfg["work_hours"]["end"]
    start_str = f"{start}am" if start < 12 else f"{start - 12}pm" if start > 12 else "12pm"
    end_str = f"{end}am" if end < 12 else f"{end - 12}pm" if end > 12 else "12pm"
    _line(f"- Work hours: {start_str}-{end_str}")
    _line(f"- Travel mode: {'on' if cfg.get('travel_mode') else 'off'}")
    _line(f"- Buffer: {cfg.get('buffer_pct', 20)}%")
    for nn in cfg.get("daily_non_negotiables", []):
        _line(f"- Non-negotiable: {nn['name']} ({nn.get('hours', 1)}hr, {nn.get('block', 'evening')})")
    _line()

    # Recent Log (last 3 days)
    _line("## Recent Log")
    log_files = sorted(DAILY_LOG_DIR.glob("*.md"), reverse=True)[:3]
    if log_files:
        for lf in log_files:
            _line(f"\n### {lf.stem}")
            _line(lf.read_text(encoding="utf-8").strip())
    else:
        _line("No recent log entries.")
    _line()

    click.echo("\n".join(console_output))
