"""Daily view, weekly view, and logging commands."""

from datetime import date, datetime, timedelta
from pathlib import Path

import click
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich import box

from anchor.models import (
    urgency_ratio, days_until, available_hours, is_critical,
    next_occurrence, hours_until_occurrence,
)
from anchor.storage import (
    load_deadlines, load_recurring, load_config, DAILY_LOG_DIR,
    ensure_dirs, append_daily_log,
)

console = Console()


def _format_occurrence(dt: datetime) -> str:
    """Format a datetime as a human-friendly relative string."""
    now = datetime.now()
    delta = dt - now
    hours = delta.total_seconds() / 3600

    if dt.date() == now.date():
        return f"TONIGHT {dt.strftime('%I:%M%p').lstrip('0').lower()}"
    elif dt.date() == (now + timedelta(days=1)).date():
        return f"Tomorrow {dt.strftime('%I:%M%p').lstrip('0').lower()}"
    else:
        return f"{dt.strftime('%A')} {dt.strftime('%I:%M%p').lstrip('0').lower()}"


def run_guardian() -> None:
    """Guardian function: print warnings for anything due within 48 hours.

    Checks both one-time deadlines and recurring deadlines.
    Prints before any other command output. Silent if nothing is due.
    """
    deadlines = load_deadlines()
    recurring = load_recurring()

    alerts: list[tuple[str, str, bool]] = []  # (name, time_str, no_late)

    # One-time deadlines due within 48hrs (not done/rolling)
    for d in deadlines:
        if d.get("status") in ("done", "rolling"):
            continue
        dd = days_until(d.get("due"))
        if dd is not None and dd <= 2 and dd >= 0:
            due_dt = datetime.fromisoformat(d["due"] + "T23:59:00")
            alerts.append((d["name"], _format_occurrence(due_dt), False))

    # Recurring deadlines whose next occurrence is within 48hrs
    for rec in recurring:
        hrs = hours_until_occurrence(rec)
        if hrs <= 48:
            occ = next_occurrence(rec)
            no_late = rec.get("no_late", False)
            alerts.append((rec["name"], _format_occurrence(occ), no_late))

    if not alerts:
        return

    console.print()
    console.print("[bold red]  !! DUE WITHIN 48 HOURS:[/bold red]")
    for name, time_str, no_late in alerts:
        if no_late:
            console.print(f"  [bold red]  - {name} -- {time_str}  NO LATE[/bold red]")
        else:
            console.print(f"  [dim yellow]  - {name} -- {time_str}[/dim yellow]")
    console.print("[dim]" + "-" * 60 + "[/dim]")


def _today_log_path() -> Path:
    return DAILY_LOG_DIR / f"{date.today().isoformat()}.md"


def _generate_time_blocks(tasks: list[dict], cfg: dict) -> list[dict]:
    """Generate time blocks assigning tasks to morning/afternoon slots."""
    start = cfg["work_hours"]["start"]
    end = cfg["work_hours"]["end"]
    hours = available_hours(cfg)
    nn = cfg.get("daily_non_negotiables", [])

    # Split day into morning (start to midday) and afternoon (midday to end)
    midday = start + (end - start) // 2
    morning_hours = midday - start
    afternoon_hours = end - midday

    # Subtract NN hours from total (already done in available_hours) but track evening
    nn_evening = [n for n in nn if n.get("block") == "evening"]
    nn_other = [n for n in nn if n.get("block") != "evening"]

    # Available per slot (applying buffer proportionally)
    buffer = cfg.get("buffer_pct", 20) / 100
    if cfg.get("travel_mode"):
        buffer = 0.5 + buffer * 0.5  # travel halves further

    nn_morning = sum(n.get("hours", 0) for n in nn_other if n.get("block") == "morning")
    nn_afternoon = sum(n.get("hours", 0) for n in nn_other if n.get("block") == "afternoon")

    avail_morning = max(0, (morning_hours - nn_morning) * (1 - buffer))
    avail_afternoon = max(0, (afternoon_hours - nn_afternoon) * (1 - buffer))

    blocks = []
    current_hour = start

    # Morning: deep_work and exam tasks
    deep = [t for t in tasks if t.get("tag") in ("deep_work", "exam")]
    remaining_morning = avail_morning
    for t in deep:
        if remaining_morning <= 0:
            break
        hrs = min(t["hours_est"] - t.get("hours_done", 0), remaining_morning)
        if hrs <= 0:
            continue
        end_hour = current_hour + hrs
        blocks.append({
            "start": f"{int(current_hour)}:{int((current_hour % 1) * 60):02d}",
            "end": f"{int(end_hour)}:{int((end_hour % 1) * 60):02d}",
            "start_h": current_hour,
            "task": t["name"],
            "tag": t.get("tag", ""),
            "hours": round(hrs, 1),
        })
        current_hour = end_hour
        remaining_morning -= hrs

    # Afternoon: admin and meeting tasks
    current_hour = max(current_hour, midday)
    admin = [t for t in tasks if t.get("tag") in ("admin", "meeting")]
    remaining_afternoon = avail_afternoon
    for t in admin:
        if remaining_afternoon <= 0:
            break
        hrs = min(t["hours_est"] - t.get("hours_done", 0), remaining_afternoon)
        if hrs <= 0:
            continue
        end_hour = current_hour + hrs
        blocks.append({
            "start": f"{int(current_hour)}:{int((current_hour % 1) * 60):02d}",
            "end": f"{int(end_hour)}:{int((end_hour % 1) * 60):02d}",
            "start_h": current_hour,
            "task": t["name"],
            "tag": t.get("tag", ""),
            "hours": round(hrs, 1),
        })
        current_hour = end_hour
        remaining_afternoon -= hrs

    # Fill remaining slots with overflow (deep tasks that didn't fit morning)
    remaining = remaining_morning + remaining_afternoon
    overflow = [t for t in tasks if t.get("tag") not in ("deep_work", "exam", "admin", "meeting")]
    for t in overflow:
        if remaining <= 0:
            break
        hrs = min(t["hours_est"] - t.get("hours_done", 0), remaining)
        if hrs <= 0:
            continue
        end_hour = current_hour + hrs
        blocks.append({
            "start": f"{int(current_hour)}:{int((current_hour % 1) * 60):02d}",
            "end": f"{int(end_hour)}:{int((end_hour % 1) * 60):02d}",
            "start_h": current_hour,
            "task": t["name"],
            "tag": t.get("tag", ""),
            "hours": round(hrs, 1),
        })
        current_hour = end_hour
        remaining -= hrs

    # Append non-negotiables (evening)
    for nn_item in nn_evening:
        blocks.append({
            "start": "evening",
            "end": "",
            "start_h": 99,
            "task": nn_item["name"],
            "tag": "non_negotiable",
            "hours": nn_item.get("hours", 1),
        })

    return blocks


def _format_hour(h: int) -> str:
    if h == 0:
        return "12am"
    if h < 12:
        return f"{h}am"
    if h == 12:
        return "12pm"
    return f"{h - 12}pm"


def _write_standup(blocks: list[dict], cfg: dict, deadlines: list[dict]) -> None:
    """Write today's plan to daily_log as standup."""
    ensure_dirs()
    path = _today_log_path()
    lines = [f"# {date.today().isoformat()}\n"]
    lines.append("## Today's Plan\n")

    active = [d for d in deadlines if d.get("status") != "done"]
    critical = [d for d in active if is_critical(d)]
    if critical:
        lines.append("### Critical")
        for d in critical:
            lines.append(f"- **{d['name']}** (due {d.get('due', '?')})")
        lines.append("")

    if blocks:
        lines.append("### Schedule")
        for b in blocks:
            if b["end"]:
                lines.append(f"- [{b['start']}-{b['end']}] {b['task']} ({b['tag']})")
            else:
                lines.append(f"- [{b['start']}] {b['task']} ({b['tag']})")
        lines.append("")

    lines.append("## Log\n")
    path.write_text("\n".join(lines), encoding="utf-8")


@click.command("checkin")
def checkin():
    """Quick check-in: guardian warnings + summary counts."""
    run_guardian()

    deadlines = load_deadlines()
    recurring = load_recurring()
    active = [d for d in deadlines if d.get("status") not in ("done",)]
    critical = [d for d in active if is_critical(d) or d.get("status") == "critical"]
    overdue = [d for d in active if (dd := days_until(d.get("due"))) is not None and dd < 0]

    console.print(
        f"Active: {len(active)}  |  Critical: [red]{len(critical)}[/red]  |  "
        f"Overdue: [red]{len(overdue)}[/red]  |  Recurring: {len(recurring)}"
    )


@click.command("today")
def show_today():
    """Show today's plan: critical items, time blocks, and non-negotiables."""
    run_guardian()

    cfg = load_config()
    hours = available_hours(cfg)

    deadlines = load_deadlines()
    active = [t for t in deadlines if t.get("status") != "done"]
    active.sort(key=urgency_ratio)

    nn = cfg.get("daily_non_negotiables", [])
    travel = cfg.get("travel_mode", False)

    # Categorize
    critical = [t for t in active if is_critical(t) or t.get("status") == "critical"]
    overdue = [t for t in active if (d := days_until(t.get("due"))) is not None and d < 0]
    due_week = [t for t in active if (d := days_until(t.get("due"))) is not None and 0 <= d <= 7
                and t not in critical]
    slipped = [t for t in active if t.get("status") == "slipped"]

    # Header
    mode = "  [bold red]TRAVEL MODE[/bold red]" if travel else ""
    console.print(Panel(
        f"[bold]{date.today().strftime('%A, %B %d, %Y')}[/bold]{mode}\n"
        f"Available: [cyan]{hours}h[/cyan]  |  Active: {len(active)}  |  "
        f"Critical: [red]{len(critical)}[/red]  |  Overdue: [red]{len(overdue)}[/red]",
        title="anchor",
        border_style="blue",
    ))

    # 1. CRITICAL
    if critical:
        console.print("\n[bold red]CRITICAL (due within 48hrs)[/bold red]")
        for t in critical:
            hrs_left = max(t["hours_est"] - t.get("hours_done", 0), 0)
            console.print(
                f"  [red]![/red] {t['name']}  "
                f"(due {t.get('due', '?')}, {hrs_left:.1f}h left)"
            )

    # Overdue not already in critical
    overdue_extra = [t for t in overdue if t not in critical]
    if overdue_extra:
        console.print("\n[bold red]OVERDUE[/bold red]")
        for t in overdue_extra:
            console.print(f"  [red]![/red] {t['name']}  (was due {t['due']})")

    # 2. DUE THIS WEEK
    if due_week:
        console.print("\n[yellow]DUE THIS WEEK[/yellow]")
        for t in due_week:
            d = days_until(t["due"])
            hrs_left = max(t["hours_est"] - t.get("hours_done", 0), 0)
            console.print(f"  [yellow]>[/yellow] {t['name']}  ({d}d, {hrs_left:.1f}h left)")

    # 3. SLIPPED
    if slipped:
        console.print("\n[dark_orange]SLIPPED[/dark_orange]")
        for t in slipped:
            last_slip = t.get("slip_log", [{}])[-1] if t.get("slip_log") else {}
            reason = last_slip.get("reason", "")
            orig = last_slip.get("from", "?")
            console.print(
                f"  [dark_orange]~[/dark_orange] {t['name']}  "
                f"(was {orig}, reason: {reason})"
            )

    # 4. TIME BLOCKS
    if travel:
        # Travel mode: only critical + non-negotiables
        plan_tasks = critical
    else:
        plan_tasks = active

    blocks = _generate_time_blocks(plan_tasks, cfg)

    console.print(f"\n[bold]SUGGESTED TIME BLOCKS[/bold] ({hours}h available)")
    if blocks:
        table = Table(box=box.SIMPLE, show_header=True, show_edge=False)
        table.add_column("Time", style="cyan")
        table.add_column("Task")
        table.add_column("Tag", style="dim")
        table.add_column("Hrs", justify="right")
        for b in blocks:
            time_str = f"[{b['start']}-{b['end']}]" if b["end"] else f"[{b['start']}]"
            table.add_row(time_str, b["task"], b["tag"], f"{b['hours']}h")
        console.print(table)
    else:
        console.print("  [dim]No tasks to schedule.[/dim]")

    # 5. NON-NEGOTIABLES (always shown)
    if nn:
        console.print("\n[cyan]NON-NEGOTIABLES[/cyan]")
        for item in nn:
            console.print(
                f"  [cyan]-[/cyan] {item['name']}  "
                f"({item.get('block', 'evening')} / {item.get('hours', 1)}h)"
            )

    # Write standup
    _write_standup(blocks, cfg, deadlines)
    console.print(f"\n[dim]Standup written to {_today_log_path()}[/dim]")


@click.command("week")
def show_week():
    """Show weekly view: completed, slipped, upcoming, crunch detection."""
    cfg = load_config()
    deadlines = load_deadlines()
    today = date.today()
    week_start = today - timedelta(days=today.weekday())  # Monday
    week_end = week_start + timedelta(days=6)

    # 1. COMPLETED THIS WEEK
    completed = [
        d for d in deadlines
        if d.get("status") == "done"
        and d.get("done_date")
        and week_start <= date.fromisoformat(d["done_date"]) <= week_end
    ]
    if completed:
        console.print("[bold green]COMPLETED THIS WEEK[/bold green]")
        for d in completed:
            console.print(f"  [green]>[/green] {d['name']}  (done {d['done_date']})")
    else:
        console.print("[dim]No completions this week yet.[/dim]")

    # 2. SLIPPED THIS WEEK
    slipped = []
    for d in deadlines:
        for slip in d.get("slip_log", []):
            if week_start <= date.fromisoformat(slip["date"]) <= week_end:
                slipped.append((d, slip))
                break

    if slipped:
        console.print("\n[dark_orange]SLIPPED THIS WEEK[/dark_orange]")
        for d, slip in slipped:
            console.print(
                f"  [dark_orange]~[/dark_orange] {d['name']}  "
                f"({slip.get('from', '?')} -> {slip.get('to', '?')}: {slip.get('reason', '')})"
            )

    # 3. UPCOMING (14 days)
    active = [d for d in deadlines if d.get("status") not in ("done",)]
    upcoming = []
    for d in active:
        dt = days_until(d.get("due"))
        if dt is not None and 0 <= dt <= 14:
            upcoming.append(d)
    upcoming.sort(key=urgency_ratio)

    if upcoming:
        console.print("\n[bold]UPCOMING (14 days)[/bold]")
        table = Table(box=box.SIMPLE_HEAD, show_edge=False)
        table.add_column("Task")
        table.add_column("Due", style="yellow")
        table.add_column("Days", justify="right")
        table.add_column("Hrs Left", justify="right")
        table.add_column("Urgency", justify="right")

        for d in upcoming:
            dt = days_until(d["due"])
            hrs_left = max(d["hours_est"] - d.get("hours_done", 0), 0)
            urg = urgency_ratio(d)
            urg_style = "bold red" if urg < 1.0 else "yellow" if urg < 3.0 else ""
            table.add_row(
                d["name"], d["due"], f"{dt}d", f"{hrs_left:.1f}h",
                f"[{urg_style}]{urg:.1f}[/{urg_style}]" if urg_style else f"{urg:.1f}",
            )
        console.print(table)

    # 4. CRUNCH DETECTION — any 3-day window with >2 deadlines
    console.print("\n[bold]CRUNCH DETECTION[/bold]")
    crunch_found = False
    for i in range(14):
        window_start = today + timedelta(days=i)
        window_end = window_start + timedelta(days=2)
        window_tasks = [
            d for d in active
            if d.get("due") and window_start <= date.fromisoformat(d["due"]) <= window_end
        ]
        if len(window_tasks) > 2:
            crunch_found = True
            names = ", ".join(d["name"] for d in window_tasks)
            console.print(
                f"  [red]![/red] {window_start.isoformat()} - {window_end.isoformat()}: "
                f"{len(window_tasks)} deadlines ({names})"
            )

            # 5. SUGGESTED PREP
            for d in window_tasks:
                hrs_left = max(d["hours_est"] - d.get("hours_done", 0), 0)
                avail = available_hours(cfg)
                days_needed = hrs_left / max(avail, 0.5)
                start_by = date.fromisoformat(d["due"]) - timedelta(days=int(days_needed) + 1)
                if start_by <= today:
                    console.print(
                        f"      [yellow]Start NOW:[/yellow] {d['name']} "
                        f"({hrs_left:.1f}h remaining)"
                    )
                else:
                    console.print(
                        f"      Start by {start_by.isoformat()}: {d['name']} "
                        f"({hrs_left:.1f}h remaining)"
                    )

    if not crunch_found:
        console.print("  [green]No crunch points detected in the next 14 days.[/green]")


@click.command("log")
@click.argument("entry", nargs=-1)
@click.option("--show", is_flag=True, help="Show today's log")
def daily_log(entry, show):
    """Append to or view today's daily log.

    anchor log "Finished ch5 outline"
    anchor log --show
    """
    ensure_dirs()
    path = _today_log_path()

    if show:
        if path.exists():
            console.print(Panel(
                path.read_text(encoding="utf-8"),
                title=str(path.name),
                border_style="blue",
            ))
        else:
            console.print("[dim]No log for today yet.[/dim]")
        return

    if not entry:
        console.print("[red]Provide a log entry, or use --show to view.[/red]")
        raise SystemExit(1)

    text = " ".join(entry)
    append_daily_log(text)
    timestamp = datetime.now().strftime("%H:%M")
    console.print(f"[green]Logged at {timestamp}.[/green]")
