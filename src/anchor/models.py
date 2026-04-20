"""Data helpers for deadlines, capacity, urgency, and fuzzy matching."""

import re
from datetime import date, datetime, timedelta
from difflib import get_close_matches
from typing import Optional

from dateutil import parser as dateparser


def slugify(name: str) -> str:
    s = name.lower().strip()
    s = re.sub(r"[^a-z0-9]+", "-", s)
    return s.strip("-")


def unique_id(name: str, existing_ids: set[str]) -> str:
    """Generate a unique slugified id, appending -2, -3, … on collision."""
    base = slugify(name)
    if base not in existing_ids:
        return base
    n = 2
    while f"{base}-{n}" in existing_ids:
        n += 1
    return f"{base}-{n}"


def parse_date(text: str) -> date:
    return dateparser.parse(text).date()


def make_deadline(
    name: str,
    due: Optional[str],
    *,
    hours_est: float = 2.0,
    tag: str = "deep_work",
    source: str = "manual",
    notes: str = "",
    id_override: Optional[str] = None,
    existing_ids: Optional[set[str]] = None,
) -> dict:
    due_date = None
    if due is not None:
        due_date = parse_date(due).isoformat()

    task_id = id_override or unique_id(name, existing_ids or set())

    return {
        "id": task_id,
        "name": name,
        "due": due_date,
        "status": "pending",
        "hours_est": hours_est,
        "hours_done": 0.0,
        "tag": tag,
        "source": source,
        "slip_log": [],
        "created": date.today().isoformat(),
        "done_date": None,
        "notes": notes,
    }


# ── urgency ─────────────────────────────────────────────────────────

def days_until(due_date: Optional[str]) -> Optional[int]:
    if due_date is None:
        return None
    d = date.fromisoformat(due_date)
    return (d - date.today()).days


def urgency_ratio(item: dict) -> float:
    """Lower = more urgent.  due=null → 999."""
    d = days_until(item.get("due"))
    if d is None:
        return 999.0
    remaining_hours = max(item.get("hours_est", 2) - item.get("hours_done", 0), 0.5)
    return d / remaining_hours


def is_critical(item: dict) -> bool:
    d = days_until(item.get("due"))
    if d is None:
        return False
    return d <= 2 and item.get("status") in ("pending", "critical")


def auto_critical(deadlines: list[dict]) -> list[dict]:
    """Auto-set status to critical when due within 48hrs and pending."""
    for item in deadlines:
        if is_critical(item) and item.get("status") == "pending":
            item["status"] = "critical"
    return deadlines


# ── capacity ────────────────────────────────────────────────────────

def available_hours(cfg: dict) -> float:
    start = cfg["work_hours"]["start"]
    end = cfg["work_hours"]["end"]
    raw = max(0, end - start)

    nn_hours = sum(nn.get("hours", 0) for nn in cfg.get("daily_non_negotiables", []))
    raw = max(0, raw - nn_hours)

    buffer = cfg.get("buffer_pct", 20) / 100
    usable = raw * (1 - buffer)

    if cfg.get("travel_mode"):
        usable /= 2

    return round(usable, 1)


# ── fuzzy matching ──────────────────────────────────────────────────

def fuzzy_find(query: str, deadlines: list[dict], threshold: float = 0.4) -> list[dict]:
    """Return matching deadlines — exact id first, then fuzzy on name/id."""
    # exact id match
    for d in deadlines:
        if d["id"] == query:
            return [d]

    # fuzzy on ids and names
    ids = [d["id"] for d in deadlines]
    names = [d["name"].lower() for d in deadlines]

    id_matches = get_close_matches(query, ids, n=3, cutoff=threshold)
    name_matches = get_close_matches(query.lower(), names, n=3, cutoff=threshold)

    results = []
    seen = set()
    for d in deadlines:
        if d["id"] in id_matches or d["name"].lower() in name_matches:
            if d["id"] not in seen:
                results.append(d)
                seen.add(d["id"])
    return results


def resolve_task(query: str, deadlines: list[dict]) -> dict:
    """Resolve a query to exactly one task, or raise SystemExit with suggestions."""
    from rich.console import Console
    console = Console()

    matches = fuzzy_find(query, deadlines)
    if len(matches) == 1:
        return matches[0]
    if len(matches) == 0:
        console.print(f"[red]No task found matching '{query}'.[/red]")
        raise SystemExit(1)

    console.print(f"[yellow]Multiple matches for '{query}':[/yellow]")
    for i, m in enumerate(matches, 1):
        console.print(f"  {i}. {m['id']}  —  {m['name']}")

    import click
    choice = click.prompt("Which one?", type=int, default=1)
    if 1 <= choice <= len(matches):
        return matches[choice - 1]
    console.print("[red]Invalid choice.[/red]")
    raise SystemExit(1)


# ── recurring deadlines ─────────────────────────────────────────────

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def next_occurrence(rec: dict) -> datetime:
    """Compute the next occurrence of a recurring deadline as a datetime.

    Weekly: next calendar occurrence of `day` at `time`.
    Daily: today at `time` if not yet passed, else tomorrow at `time`.
    """
    now = datetime.now()
    h, m = (int(x) for x in rec.get("time", "23:59").split(":"))

    if rec.get("frequency") == "daily":
        candidate = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if candidate <= now:
            candidate += timedelta(days=1)
        return candidate

    # weekly
    target_day = rec.get("day", "sunday").lower()
    target_idx = WEEKDAYS.index(target_day)  # 0=monday
    current_idx = now.weekday()
    days_ahead = (target_idx - current_idx) % 7
    candidate = (now + timedelta(days=days_ahead)).replace(
        hour=h, minute=m, second=0, microsecond=0,
    )
    if candidate <= now:
        candidate += timedelta(days=7)
    return candidate


def hours_until_occurrence(rec: dict) -> float:
    """Hours from now until the next occurrence."""
    delta = next_occurrence(rec) - datetime.now()
    return delta.total_seconds() / 3600


# ── sorting ─────────────────────────────────────────────────────────

def sort_by_due(deadlines: list[dict]) -> list[dict]:
    """Sort by due date ascending, nulls last."""
    def key(d):
        if d.get("due") is None:
            return "9999-99-99"
        return d["due"]
    return sorted(deadlines, key=key)
