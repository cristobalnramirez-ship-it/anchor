"""Deadline CRUD commands: add, ls, edit, done, rm, slip."""

from datetime import date

import click
from rich.console import Console
from rich.table import Table
from rich import box

from anchor.models import (
    make_deadline, urgency_ratio, days_until, is_critical,
    resolve_task, parse_date, unique_id,
)
from anchor.storage import load_deadlines, save_deadlines, append_daily_log

console = Console()

VALID_TAGS = ("deep_work", "admin", "meeting", "non_negotiable", "exam")


@click.command("add")
@click.argument("task")
@click.option("--due", default=None, help="ISO date or natural language ('next thursday')")
@click.option("--hours", type=float, default=2.0, help="Estimated hours (default 2.0)")
@click.option("--tag", type=click.Choice(VALID_TAGS), default="deep_work")
@click.option("--notes", "-n", default="")
def add_deadline(task, due, hours, tag, notes):
    """Add a deadline.  anchor add "Ch 5 draft" --due 2026-04-20 --hours 10"""
    if due is None:
        due = click.prompt("Due date (ISO or natural language, 'none' for rolling)")
    if due.lower() in ("none", "rolling", "null", ""):
        due = None

    deadlines = load_deadlines()
    existing_ids = {d["id"] for d in deadlines}

    try:
        item = make_deadline(
            task, due,
            hours_est=hours, tag=tag, notes=notes,
            existing_ids=existing_ids,
        )
    except (ValueError, TypeError) as e:
        console.print(f"[red]Date parse error:[/red] {e}")
        console.print("[dim]Accepted: 2026-04-09, 'next thursday', 'April 9, 2026'[/dim]")
        raise SystemExit(1)

    deadlines.append(item)
    save_deadlines(deadlines)

    due_str = item["due"] or "rolling"
    console.print(f"[green]Added:[/green] {task}")
    console.print(f"  id: {item['id']}  |  due: {due_str}  |  ~{hours}h  |  {tag}")


@click.command("ls")
@click.option("--all", "-a", "show_all", is_flag=True, help="Include done items")
@click.option("--tag", "-t", default=None, help="Filter by tag")
@click.option("--status", "-s", default=None, help="Filter by status")
def list_deadlines(show_all, tag, status):
    """List deadlines sorted by urgency ratio."""
    deadlines = load_deadlines()
    if not show_all:
        deadlines = [d for d in deadlines if d.get("status") != "done"]
    if tag:
        deadlines = [d for d in deadlines if d.get("tag") == tag]
    if status:
        deadlines = [d for d in deadlines if d.get("status") == status]

    deadlines.sort(key=urgency_ratio)

    if not deadlines:
        console.print("[dim]No deadlines found.[/dim]")
        return

    table = Table(box=box.SIMPLE_HEAD, show_edge=False)
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Name")
    table.add_column("Due", style="yellow")
    table.add_column("Left", justify="right")
    table.add_column("Hrs", justify="right")
    table.add_column("Tag", style="dim")
    table.add_column("Status")
    table.add_column("Urg", justify="right")

    for d in deadlines:
        remaining = days_until(d.get("due"))
        if remaining is None:
            day_str = "[dim]rolling[/dim]"
        elif remaining < 0:
            day_str = f"[bold red]{remaining}d[/bold red]"
        elif remaining <= 2:
            day_str = f"[red]{remaining}d[/red]"
        elif remaining <= 7:
            day_str = f"[yellow]{remaining}d[/yellow]"
        else:
            day_str = f"{remaining}d"

        hrs_left = max(d.get("hours_est", 2) - d.get("hours_done", 0), 0)
        hrs_str = f"{hrs_left:.1f}"

        st = d.get("status", "pending")
        status_map = {
            "done": "[green]done[/green]",
            "critical": "[bold red]critical[/bold red]",
            "slipped": "[dark_orange]slipped[/dark_orange]",
            "rolling": "[dim]rolling[/dim]",
            "pending": "pending",
        }
        st_str = status_map.get(st, st)

        urg = urgency_ratio(d)
        urg_str = f"[bold red]{urg:.1f}[/bold red]" if urg < 1.0 else f"{urg:.1f}"

        table.add_row(
            d["id"], d["name"], d.get("due") or "-", day_str,
            hrs_str, d.get("tag", ""), st_str, urg_str,
        )

    console.print(table)


@click.command("edit")
@click.argument("task_id")
@click.option("--name", default=None)
@click.option("--due", default=None)
@click.option("--hours", type=float, default=None)
@click.option("--tag", type=click.Choice(VALID_TAGS), default=None)
@click.option("--notes", "-n", default=None)
@click.option("--hours-done", type=float, default=None, help="Set hours completed")
@click.option("--status", type=click.Choice(["pending", "in_progress", "blocked", "done", "slipped", "rolling", "critical"]), default=None)
def edit_deadline(task_id, name, due, hours, tag, notes, hours_done, status):
    """Edit fields of an existing deadline. Shows before/after diff."""
    deadlines = load_deadlines()
    task = resolve_task(task_id, deadlines)

    changes = []

    def _set(field, new_val, fmt=str):
        old = task.get(field)
        if new_val is not None and new_val != old:
            changes.append((field, old, new_val))
            task[field] = new_val

    if name is not None:
        _set("name", name)
    if due is not None:
        try:
            new_due = parse_date(due).isoformat()
        except (ValueError, TypeError) as e:
            console.print(f"[red]Date parse error:[/red] {e}")
            raise SystemExit(1)
        _set("due", new_due)
    if hours is not None:
        _set("hours_est", hours)
    if tag is not None:
        _set("tag", tag)
    if notes is not None:
        _set("notes", notes)
    if hours_done is not None:
        _set("hours_done", hours_done)
    if status is not None:
        _set("status", status)
        if status == "done":
            from datetime import date
            task["done_date"] = date.today().isoformat()

    if not changes:
        console.print("[dim]No changes.[/dim]")
        return

    save_deadlines(deadlines)

    console.print(f"[green]Updated:[/green] {task['name']}")
    for field, old, new in changes:
        console.print(f"  {field}: [red]{old}[/red] ->[green]{new}[/green]")


@click.command("done")
@click.argument("task")
def mark_done(task):
    """Mark a task as done (fuzzy match on name or id)."""
    deadlines = load_deadlines()
    item = resolve_task(task, deadlines)

    item["status"] = "done"
    item["done_date"] = date.today().isoformat()
    save_deadlines(deadlines)

    append_daily_log(f"Completed: {item['name']}")
    console.print(f"[green]Marked done:[/green] {item['name']}")


@click.command("rm")
@click.argument("task_id")
@click.confirmation_option(prompt="Delete this deadline?")
def remove_deadline(task_id):
    """Remove a deadline permanently."""
    deadlines = load_deadlines()
    item = resolve_task(task_id, deadlines)
    deadlines = [d for d in deadlines if d["id"] != item["id"]]
    save_deadlines(deadlines)
    console.print(f"[green]Removed:[/green] {item['name']}")


@click.command("slip")
@click.argument("task")
@click.option("--reason", "-r", default="", help="Why it slipped")
@click.option("--to", "new_due", default=None, help="New due date or 'rolling'")
def slip_task(task, reason, new_due):
    """Slip a deadline: record the slip and optionally set a new due date."""
    deadlines = load_deadlines()
    item = resolve_task(task, deadlines)

    if not reason:
        reason = click.prompt("Reason for slipping")

    old_due = item.get("due")

    slip_entry = {
        "date": date.today().isoformat(),
        "reason": reason,
        "from": old_due,
    }

    if new_due is None:
        new_due = click.prompt("New due date (ISO date or 'rolling')")

    if new_due.lower() in ("rolling", "none", "null"):
        item["due"] = None
        item["status"] = "rolling"
        slip_entry["to"] = "rolling"
    else:
        try:
            parsed = parse_date(new_due).isoformat()
        except (ValueError, TypeError) as e:
            console.print(f"[red]Date parse error:[/red] {e}")
            raise SystemExit(1)
        item["due"] = parsed
        item["status"] = "slipped"
        slip_entry["to"] = parsed

    if "slip_log" not in item:
        item["slip_log"] = []
    item["slip_log"].append(slip_entry)

    save_deadlines(deadlines)
    append_daily_log(f"Slipped: {item['name']} -- {reason}")

    new_str = item["due"] or "rolling"
    console.print(f"[dark_orange]Slipped:[/dark_orange] {item['name']}")
    console.print(f"  {old_due or 'none'} ->{new_str}  ({reason})")
