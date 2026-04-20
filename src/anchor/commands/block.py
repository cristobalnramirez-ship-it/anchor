"""Block scheduling command."""

import click
from rich.console import Console
from rich.table import Table
from rich import box

from anchor.models import urgency_ratio, available_hours
from anchor.storage import load_deadlines, load_config

console = Console()


@click.command("block")
@click.option("--hours", "-h", "total_hours", type=float, required=True, help="Available hours")
def generate_blocks(total_hours):
    """Generate a schedule from N available hours.

    anchor block --hours 6
    """
    cfg = load_config()
    buffer = cfg.get("buffer_pct", 20) / 100
    usable = total_hours * (1 - buffer)

    deadlines = load_deadlines()
    active = [d for d in deadlines if d.get("status") not in ("done",)]
    active.sort(key=urgency_ratio)

    nn = cfg.get("daily_non_negotiables", [])
    start_hour = cfg["work_hours"]["start"]
    midday = start_hour + (cfg["work_hours"]["end"] - start_hour) // 2

    # Partition by tag
    morning_tasks = [d for d in active if d.get("tag") in ("deep_work", "exam")]
    afternoon_tasks = [d for d in active if d.get("tag") in ("admin", "meeting")]
    other_tasks = [d for d in active if d.get("tag") not in ("deep_work", "exam", "admin", "meeting")]

    console.print(f"\n[bold]Schedule[/bold]  ({total_hours}h input, {usable:.1f}h after {cfg['buffer_pct']}% buffer)\n")

    table = Table(box=box.SIMPLE, show_edge=False)
    table.add_column("Time", style="cyan", min_width=14)
    table.add_column("Task")
    table.add_column("Tag", style="dim")
    table.add_column("Hrs", justify="right")
    table.add_column("Urgency", justify="right")

    remaining = usable
    current = float(start_hour)

    def _format_time(h: float) -> str:
        hour = int(h)
        minute = int((h % 1) * 60)
        suffix = "am" if hour < 12 else "pm"
        display = hour if hour <= 12 else hour - 12
        if display == 0:
            display = 12
        return f"{display}:{minute:02d}{suffix}"

    def _add_tasks(tasks, remaining, current):
        for t in tasks:
            if remaining <= 0:
                break
            hrs_left = max(t["hours_est"] - t.get("hours_done", 0), 0)
            if hrs_left <= 0:
                continue
            hrs = min(hrs_left, remaining)
            end = current + hrs
            urg = urgency_ratio(t)
            urg_str = f"[bold red]{urg:.1f}[/bold red]" if urg < 1.0 else f"{urg:.1f}"
            table.add_row(
                f"{_format_time(current)}-{_format_time(end)}",
                t["name"], t.get("tag", ""), f"{hrs:.1f}h", urg_str,
            )
            remaining -= hrs
            current = end
        return remaining, current

    # Morning: deep_work/exam
    remaining, current = _add_tasks(morning_tasks, remaining, current)

    # Jump to afternoon if needed
    if current < midday and afternoon_tasks:
        current = float(midday)

    # Afternoon: admin/meeting
    remaining, current = _add_tasks(afternoon_tasks, remaining, current)

    # Others
    remaining, current = _add_tasks(other_tasks, remaining, current)

    # Non-negotiables
    for item in nn:
        table.add_row(
            f"[{item.get('block', 'evening')}]",
            item["name"], "non_negotiable",
            f"{item.get('hours', 1)}h", "-",
        )

    console.print(table)

    if remaining > 0:
        console.print(f"\n  [dim]{remaining:.1f}h unscheduled (buffer/flex time)[/dim]")
