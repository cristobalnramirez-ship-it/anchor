# CLAUDE.md — anchor

## Project

`anchor` is a Python CLI for personal deadline and executive function management. Installed as an editable package (`pip install -e .`), entry point is the `anchor` command.

## Structure

```
src/anchor/              # Python package (src layout)
  cli.py                 # Click group, wires all commands (entry point: cli())
  models.py              # Slugify, fuzzy match, urgency ratio, date parsing, capacity math, next_occurrence()
  storage.py             # YAML read/write for deadlines/recurring/config/projects, daily log append
  commands/
    deadline.py          # add, ls, edit, done, rm, slip
    daily.py             # today, week, log, checkin — display + time blocks + guardian function
    block.py             # Standalone block scheduling (anchor block --hours N)
    ingest.py            # PDF/DOCX/MD/TXT date extraction and interactive ingestion
    config_cmd.py        # init, config show/set/travel, recur add/ls/rm
    context.py           # Full markdown context export (pipeable)
pyproject.toml           # Package config, dependencies, entry point
```

Data lives in `~/.anchor/` (deadlines.yaml, config.yaml, daily_log/, syllabi/).

## Commands

`anchor init | add | ls | edit | done | rm | slip | today | week | log | checkin | block | ingest | config | recur add|ls|rm | context`

## Dev notes

- Requires Python >=3.10 (uses walrus operator, `set[str]` type hints)
- Uses `src/` layout — `pyproject.toml` has `[tool.setuptools.packages.find] where = ["src"]`
- Dependencies: rich, pyyaml, pdfplumber, python-docx, click, python-dateutil
- `save_deadlines()` auto-runs `auto_critical()` and `sort_by_due()` on every write
- `resolve_task()` in models.py is the shared fuzzy-match-then-prompt flow used by done, edit, slip, rm
- deadlines.yaml is a dict with two top-level keys: `deadlines` (list) and `recurring` (list). `load_deadlines()` / `save_deadlines()` handle the `deadlines` key; `load_recurring()` / `save_recurring()` handle `recurring`. Old bare-list format is auto-migrated on first write.

## Conventions

- All dates stored as ISO strings in YAML; converted to `date` objects in code
- Urgency ratio: `days_until_due / max(hours_remaining, 0.5)` — lower = more urgent, null due = 999
- Critical auto-set: status flipped to `critical` when due <= 2 days and status is `pending` (triggered on save)
- Fuzzy matching uses `difflib.get_close_matches` on both task id and name, cutoff 0.4
- Rich console output everywhere; `anchor context` outputs plain markdown (pipeable)
- Time blocks: deep_work/exam → morning, admin/meeting → afternoon, non_negotiables → evening

## Data Model (deadlines.yaml)

**deadlines** (list): Each entry has id (slug), name, due (ISO date or null), status (pending|done|slipped|rolling|critical), hours_est, hours_done, tag (deep_work|admin|meeting|non_negotiable|exam), slip_log (list of {date, reason, from, to}), source (manual|ingested), created, done_date, notes

**recurring** (list): Each entry has name, frequency (weekly|daily), day (monday-sunday, for weekly), time (HH:MM 24hr), tag, no_late (bool — if true, shown with NO LATE marker in guardian output), course (optional context string)

## Guardian Function (daily.py: run_guardian)

Runs automatically at the start of `anchor today` and `anchor checkin`. Cannot be skipped, prints before any other output. Checks both one-time deadlines (due within 48hrs, status not done/rolling) and recurring deadlines (next_occurrence() within 48hrs). Silent if nothing is due. Output: red+bold for no_late items, dim yellow for others, followed by a rule separator.

## Recurring Deadlines (models.py: next_occurrence)

`next_occurrence(rec)` returns a datetime for the next occurrence:
- **weekly**: find next calendar occurrence of `day` at `time`; if this week's occurrence has passed, return next week's
- **daily**: today at `time` if not yet passed, else tomorrow at `time`

`anchor init` prompts to set up recurring deadlines interactively (or skip). `anchor recur add` adds one post-init. `anchor recur ls` lists all with next occurrence. `anchor recur rm` removes by name (fuzzy match).

## Scheduling Logic (daily.py / block.py)

Urgency sort → assign deep_work/exam to morning, admin/meeting to afternoon, non_negotiables from config to evening. Usable hours = available * (1 - buffer_pct/100). Travel mode halves capacity further. Rolling tasks (due=null) get urgency=999, sorted last.
