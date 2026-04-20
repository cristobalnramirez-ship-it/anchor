"""Config, init, and recurring deadline commands."""

import click
from rich.console import Console
from rich.syntax import Syntax
from rich.table import Table
from rich import box

import yaml

from anchor.storage import (
    load_config, save_config, ensure_dirs, CONFIG_FILE, DATA_DIR,
    DAILY_LOG_DIR, SYLLABI_DIR, DEADLINES_FILE,
    load_recurring, save_recurring,
)
from anchor.models import next_occurrence

console = Console()

VALID_TAGS = ("deep_work", "admin", "meeting", "non_negotiable", "exam")
VALID_FREQUENCIES = ("daily", "weekly")
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _prompt_recurring_entry() -> dict:
    """Interactively build one recurring deadline entry."""
    name = click.prompt("  Name")
    freq = click.prompt("  Frequency", type=click.Choice(VALID_FREQUENCIES), default="weekly")
    day = None
    if freq == "weekly":
        day = click.prompt("  Day", type=click.Choice(WEEKDAYS)).lower()
    time = click.prompt("  Time (HH:MM, 24hr)", default="23:59")
    tag = click.prompt("  Tag", type=click.Choice(VALID_TAGS), default="admin")
    no_late = click.confirm("  No late submissions? (mark with NO LATE)", default=False)
    course = click.prompt("  Course/context (optional, enter to skip)", default="")

    entry = {
        "name": name,
        "frequency": freq,
        "time": time,
        "tag": tag,
        "no_late": no_late,
    }
    if day:
        entry["day"] = day
    if course:
        entry["course"] = course
    return entry


@click.command("init")
def init_anchor():
    """Create ~/.anchor/ and all subdirectories with default config."""
    ensure_dirs()
    load_config()
    if not DEADLINES_FILE.exists():
        DEADLINES_FILE.write_text(
            yaml.dump({"deadlines": [], "recurring": []}, default_flow_style=False),
            encoding="utf-8",
        )

    console.print(f"[green]Initialized anchor at {DATA_DIR}[/green]")
    console.print(f"  config:    {CONFIG_FILE}")
    console.print(f"  deadlines: {DEADLINES_FILE}")
    console.print(f"  daily_log: {DAILY_LOG_DIR}")
    console.print(f"  syllabi:   {SYLLABI_DIR}")

    # Prompt for recurring deadlines
    console.print()
    if click.confirm("Set up recurring deadlines now?", default=True):
        recurring = load_recurring()
        while True:
            console.print()
            entry = _prompt_recurring_entry()
            recurring.append(entry)
            occ = next_occurrence(entry)
            console.print(f"  [green]Added:[/green] {entry['name']} (next: {occ.strftime('%A %I:%M%p')})")
            if not click.confirm("\n  Add another?", default=False):
                break
        save_recurring(recurring)
        console.print(f"\n[green]Saved {len(recurring)} recurring deadline(s).[/green]")
    else:
        console.print("[dim]Skipped. Use 'anchor recur add' later.[/dim]")


@click.group("recur")
def recur_group():
    """Manage recurring deadlines."""
    pass


@recur_group.command("add")
def recur_add():
    """Add a recurring deadline interactively."""
    entry = _prompt_recurring_entry()
    recurring = load_recurring()
    recurring.append(entry)
    save_recurring(recurring)
    occ = next_occurrence(entry)
    console.print(f"[green]Added:[/green] {entry['name']} (next: {occ.strftime('%A %I:%M%p')})")


@recur_group.command("ls")
def recur_list():
    """List all recurring deadlines."""
    recurring = load_recurring()
    if not recurring:
        console.print("[dim]No recurring deadlines.[/dim]")
        return

    table = Table(box=box.SIMPLE_HEAD, show_edge=False)
    table.add_column("Name")
    table.add_column("Freq")
    table.add_column("Day/Time")
    table.add_column("Tag", style="dim")
    table.add_column("Next")
    table.add_column("Late?")

    for rec in recurring:
        occ = next_occurrence(rec)
        day_time = rec.get("day", "-") + " " + rec.get("time", "")
        if rec.get("frequency") == "daily":
            day_time = "daily " + rec.get("time", "")
        no_late = "[bold red]NO LATE[/bold red]" if rec.get("no_late") else ""
        table.add_row(
            rec["name"], rec["frequency"], day_time.strip(),
            rec.get("tag", ""), occ.strftime("%a %I:%M%p"), no_late,
        )
    console.print(table)


@recur_group.command("rm")
@click.argument("name")
def recur_remove(name):
    """Remove a recurring deadline by name (fuzzy match)."""
    from difflib import get_close_matches
    recurring = load_recurring()
    names = [r["name"] for r in recurring]

    # exact match first
    matches = [r for r in recurring if r["name"].lower() == name.lower()]
    if not matches:
        close = get_close_matches(name.lower(), [n.lower() for n in names], n=3, cutoff=0.4)
        matches = [r for r in recurring if r["name"].lower() in close]

    if not matches:
        console.print(f"[red]No recurring deadline found matching '{name}'.[/red]")
        raise SystemExit(1)

    if len(matches) > 1:
        console.print(f"[yellow]Multiple matches:[/yellow]")
        for i, m in enumerate(matches, 1):
            console.print(f"  {i}. {m['name']}")
        choice = click.prompt("Which one?", type=int, default=1)
        target = matches[choice - 1]
    else:
        target = matches[0]

    recurring = [r for r in recurring if r is not target]
    save_recurring(recurring)
    console.print(f"[green]Removed:[/green] {target['name']}")


@click.command("config")
@click.argument("action", type=click.Choice(["show", "set", "travel"]))
@click.argument("args", nargs=-1)
def config_cmd(action, args):
    """View or update config.

    \b
    anchor config show
    anchor config set timezone "America/Chicago"
    anchor config set buffer_pct 30
    anchor config travel on|off
    """
    cfg = load_config()

    if action == "show":
        text = yaml.dump(cfg, default_flow_style=False, sort_keys=False)
        console.print(Syntax(text, "yaml", theme="monokai"))

    elif action == "set":
        if len(args) < 2:
            console.print("[red]Usage: anchor config set KEY VALUE[/red]")
            raise SystemExit(1)
        key, value = args[0], " ".join(args[1:])
        if key in ("buffer_pct",):
            value = int(value)
        elif key in ("travel_mode",):
            value = value.lower() in ("true", "1", "yes", "on")
        elif key.startswith("work_hours."):
            sub = key.split(".", 1)[1]
            cfg.setdefault("work_hours", {})
            cfg["work_hours"][sub] = int(value)
            save_config(cfg)
            console.print(f"[green]Set {key} = {value}[/green]")
            return

        cfg[key] = value
        save_config(cfg)
        console.print(f"[green]Set {key} = {value}[/green]")

    elif action == "travel":
        if not args:
            status = "ON" if cfg.get("travel_mode") else "OFF"
            console.print(f"Travel mode is [bold]{status}[/bold]")
            return
        on = args[0].lower() in ("on", "true", "yes", "1")
        cfg["travel_mode"] = on
        save_config(cfg)
        status = "ON" if on else "OFF"
        console.print(f"[green]Travel mode: {status}[/green]")
