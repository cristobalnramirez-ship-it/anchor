"""Ingest syllabi and documents to extract deadlines."""

import re
import shutil
from pathlib import Path

import click
from rich.console import Console

from anchor.storage import SYLLABI_DIR, ensure_dirs, load_deadlines, save_deadlines
from anchor.models import make_deadline

console = Console()

VALID_TAGS = ("deep_work", "admin", "meeting", "non_negotiable", "exam")

# Date extraction patterns (case-insensitive)
DATE_PATTERNS = [
    # "due by/on <date>", "deadline: <date>", "submit by/on <date>"
    re.compile(
        r'(?:due\s+(?:by|on)?\s*|deadline:?\s*|submitt?(?:ed)?\s+(?:by|on)?\s*)'
        r'(\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*'
        r'\s+\d{1,2}(?:,?\s*\d{4})?'
        r'|\d{1,2}/\d{1,2}/\d{2,4}'
        r'|\d{4}-\d{2}-\d{2})',
        re.IGNORECASE,
    ),
    # "<Month> DD, YYYY" standalone
    re.compile(
        r'\b((?:January|February|March|April|May|June|July|August|September|October'
        r'|November|December)\s+\d{1,2},?\s*\d{4})\b',
        re.IGNORECASE,
    ),
    # MM/DD/YY and MM/DD/YYYY
    re.compile(r'\b(\d{1,2}/\d{1,2}/\d{2,4})\b'),
    # ISO date
    re.compile(r'\b(\d{4}-\d{2}-\d{2})\b'),
    # "<weekday>, <Month> DD"
    re.compile(
        r'\b(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday),?\s+'
        r'((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\s+\d{1,2})\b',
        re.IGNORECASE,
    ),
]


# ── Smart inference for hours and tags ──────────────────────────────

def _infer_tag(name: str, notes: str = "") -> str:
    """Infer tag from task name and notes using keyword heuristics."""
    text = (name + " " + notes).lower()

    # Meetings: lunch, coffee, meeting, 1:1, office hours, call, check-in
    if re.search(r'\b(meeting|lunch|coffee|dinner|1[:-]1|office\s*hours?|call|check[- ]?in|sync|chat)\b', text):
        return "meeting"

    # Exams: exam, midterm, final, prelim, quiz, test
    if re.search(r'\b(exam|midterm|final\s+exam|prelim|quiz|test)\b', text):
        return "exam"

    # Admin: submission, application, form, email, register, photo, paragraph, reimbursement
    if re.search(r'\b(submission|application|form|email|register|photo|paragraph|reimbursement|paperwork|invoice|receipt)\b', text):
        return "admin"

    # Non-negotiable: commencement, ceremony, deadline day markers
    if re.search(r'\b(commencement|ceremony|last\s+day|graduation|convocation)\b', text):
        return "non_negotiable"

    # Deep work (code): ship, mvp, build, code, deploy, refactor, debug, dev, hack, prototype
    if re.search(r'\b(ship|mvp|build|code|deploy|refactor|debug|dev|hack|prototype|v[0-9]|api|merge|pr|repo)\b', text):
        return "deep_work"

    # Deep work (academic): thesis, draft, paper, chapter, dissertation, essay, research, reading, presentation, project, outline, abstract, bib
    if re.search(r'\b(thesis|draft|paper|chapter|dissertation|essay|research|reading|presentation|project|outline|abstract|bib|write|writing|response|post|reaction|question)\b', text):
        return "deep_work"

    return "deep_work"  # default


def _infer_hours(name: str, tag: str, notes: str = "") -> float:
    """Infer estimated hours from task name, tag, and notes."""
    text = (name + " " + notes).lower()

    # Meetings: 1 hour default
    if tag == "meeting":
        if re.search(r'\b(lunch|dinner|coffee)\b', text):
            return 1.5
        return 1.0

    # Exams: 3 hours default
    if tag == "exam":
        if re.search(r'\b(final)\b', text):
            return 4.0
        if re.search(r'\b(prelim)\b', text):
            return 3.0
        return 2.0

    # Admin: 0.5-1 hour
    if tag == "admin":
        if re.search(r'\b(photo|paragraph|email)\b', text):
            return 0.5
        return 1.0

    # Non-negotiable: 0 hours (attendance, not work)
    if tag == "non_negotiable":
        return 0.5

    # Short writing: discussion post, response, reaction, question
    if re.search(r'\b(discussion\s+post|response|reaction\s+post|question)\b', text):
        # Check for word count hints
        wc_match = re.search(r'(\d{2,4})\s*words?', text)
        if wc_match:
            words = int(wc_match.group(1))
            return max(0.5, round(words / 300, 1))  # ~300 words/hour
        return 1.0

    # Presentations
    if re.search(r'\b(presentation|present)\b', text):
        return 3.0

    # Full papers / drafts / projects
    if re.search(r'\b(final\s+paper|final\s+project|thesis|dissertation)\b', text):
        # Check for page count hints
        pg_match = re.search(r'(\d{1,3})\s*pages?', text)
        if pg_match:
            pages = int(pg_match.group(1))
            return max(2.0, round(pages * 1.5, 1))  # ~1.5 hours per page
        return 8.0

    if re.search(r'\b(draft|chapter|outline)\b', text):
        pg_match = re.search(r'(\d{1,3})\s*pages?', text)
        if pg_match:
            pages = int(pg_match.group(1))
            return max(2.0, round(pages * 1.0, 1))
        return 5.0

    # Code: ship / MVP / build
    if re.search(r'\b(ship|mvp|build|prototype)\b', text):
        return 6.0

    # Abstract, bib, outline combos
    if re.search(r'\babstract\b', text):
        return 2.0

    # HW / homework
    if re.search(r'\b(hw|homework|problem\s+set|pset)\b', text):
        return 2.0

    # Default
    return 2.0


def _extract_text(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        import pdfplumber
        pages = []
        with pdfplumber.open(path) as pdf:
            for page in pdf.pages:
                text = page.extract_text()
                if text:
                    pages.append(text)
        return "\n".join(pages)
    elif suffix == ".docx":
        import docx
        doc = docx.Document(str(path))
        return "\n".join(p.text for p in doc.paragraphs)
    elif suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8")
    else:
        console.print(f"[red]Unsupported format: {suffix}[/red]")
        console.print("[dim]Supported: .pdf, .docx, .md, .txt[/dim]")
        raise SystemExit(1)


def _get_sentence_context(text: str, match_start: int, match_end: int) -> str:
    """Extract the surrounding sentence for a match."""
    # Go back to sentence boundary
    start = max(0, match_start - 100)
    end = min(len(text), match_end + 100)
    chunk = text[start:end]

    # Trim to sentence boundaries
    for sep in (".", "\n", ";"):
        first = chunk.find(sep)
        if first != -1 and first < (match_start - start):
            chunk = chunk[first + 1:]
        last = chunk.rfind(sep)
        if last != -1 and last > len(chunk) // 2:
            chunk = chunk[:last]

    return chunk.strip()[:150]


# ── Table extraction ────────────────────────────────────────────────

WEEKDAYS_SET = {
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "mon", "tue", "wed", "thu", "fri", "sat", "sun",
}

# Map course/type values to anchor tags
TYPE_TAG_MAP = {
    "thesis": "deep_work",
    "meeting": "meeting",
    "exam": "exam",
    "coding": "deep_work",
    "admin": "admin",
    "opportunity": "deep_work",
    "deep_work": "deep_work",
    "non_negotiable": "non_negotiable",
}


def _normalize_header(h: str) -> str:
    """Normalize a table header to a canonical key."""
    h = h.strip().lower().rstrip(".").replace(".", "")
    if h in ("date", "day", "due", "due date"):
        return "date"
    if h in ("deadline", "task", "assignment", "name", "description", "item"):
        return "name"
    if h in ("hours est", "hours", "hrs", "est hours", "hours_est", "estimate"):
        return "hours"
    if h in ("course/type", "type", "course", "tag", "category"):
        return "type"
    if h in ("notes", "note", "comments", "details"):
        return "notes"
    if h in ("time",):
        return "time"
    if h in ("no late", "no_late", "late policy"):
        return "no_late"
    return h


def _map_tag(type_val: str) -> str:
    """Map a course/type value to an anchor tag."""
    return TYPE_TAG_MAP.get(type_val.strip().lower(), "deep_work")


def _is_weekday(val: str) -> bool:
    return val.strip().lower() in WEEKDAYS_SET


def _extract_tables_docx(filepath: Path) -> list[dict]:
    """Extract tables from a .docx file. Returns list of row-dicts."""
    import docx
    doc = docx.Document(str(filepath))
    rows = []

    for table in doc.tables:
        if not table.rows:
            continue
        # First row = headers
        headers_raw = [cell.text.strip() for cell in table.rows[0].cells]
        headers = [_normalize_header(h) for h in headers_raw]

        # Need at least a date/day column and a name column
        if "date" not in headers and "name" not in headers:
            continue

        for row in table.rows[1:]:
            cells = [cell.text.strip() for cell in row.cells]
            if len(cells) != len(headers):
                continue
            row_dict = {}
            for h, c in zip(headers, cells):
                if c:
                    row_dict[h] = c
            if row_dict:
                rows.append(row_dict)

    return rows


def _extract_tables_markdown(text: str) -> list[dict]:
    """Extract markdown pipe-tables from text. Returns list of row-dicts."""
    rows = []
    lines = text.splitlines()
    i = 0

    while i < len(lines):
        line = lines[i].strip()
        # Detect markdown table header: must have pipes
        if "|" in line and i + 1 < len(lines) and re.match(r'^[\s|:-]+$', lines[i + 1].strip()):
            headers_raw = [c.strip() for c in line.split("|") if c.strip()]
            headers = [_normalize_header(h) for h in headers_raw]

            if "date" not in headers and "name" not in headers:
                i += 1
                continue

            i += 2  # skip header + separator
            while i < len(lines) and "|" in lines[i]:
                cells = [c.strip() for c in lines[i].split("|") if c.strip()]
                if len(cells) == len(headers):
                    row_dict = {}
                    for h, c in zip(headers, cells):
                        if c:
                            row_dict[h] = c
                    if row_dict:
                        rows.append(row_dict)
                i += 1
            continue
        i += 1

    return rows


def _table_rows_to_candidates(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Convert table rows to (one_time_candidates, recurring_candidates).

    One-time: rows where date column has a parseable date.
    Recurring: rows where date column has a weekday name.
    """
    from dateutil import parser as dateparser

    one_time = []
    recurring = []

    for row in rows:
        date_val = row.get("date", "")
        name_val = row.get("name", date_val)
        hours_val = row.get("hours", "")
        type_val = row.get("type", "")
        notes_val = row.get("notes", "")
        time_val = row.get("time", "23:59")
        no_late_val = row.get("no_late", "")

        # Infer tag: try column value first, fall back to name-based inference
        if type_val:
            mapped = _map_tag(type_val)
            # If column value didn't match any known type, infer from name instead
            if mapped == "deep_work" and type_val.strip().lower() not in TYPE_TAG_MAP:
                tag = _infer_tag(name_val, notes_val)
            else:
                tag = mapped
        else:
            tag = _infer_tag(name_val, notes_val)

        # Infer hours: use column value if present, otherwise infer from name+tag
        if hours_val:
            try:
                hours_f = float(hours_val)
            except (ValueError, TypeError):
                hours_f = _infer_hours(name_val, tag, notes_val)
        else:
            hours_f = _infer_hours(name_val, tag, notes_val)

        # Check if this is a recurring row (weekday name)
        if _is_weekday(date_val):
            day = date_val.strip().lower()
            # Normalize short day names
            day_map = {"mon": "monday", "tue": "tuesday", "wed": "wednesday",
                       "thu": "thursday", "fri": "friday", "sat": "saturday", "sun": "sunday"}
            day = day_map.get(day, day)

            no_late = no_late_val.strip().lower() in ("yes", "true", "1", "y", "x")
            recurring.append({
                "type": "recurring",
                "name": name_val,
                "frequency": "weekly",
                "day": day,
                "time": time_val,
                "tag": tag,
                "no_late": no_late,
                "notes": notes_val,
                "context": f"Recurring: {name_val} every {day} at {time_val}",
            })
            continue

        # Try to parse as a date
        if date_val:
            try:
                parsed = dateparser.parse(date_val, fuzzy=False)
                if parsed and parsed.year >= 2024:
                    one_time.append({
                        "type": "one_time",
                        "date": parsed.date().isoformat(),
                        "context": name_val,
                        "name": name_val,
                        "hours": str(hours_f),
                        "tag": tag,
                        "notes": notes_val,
                    })
            except (ValueError, OverflowError):
                pass

    return one_time, recurring


def _extract_all_tables(filepath: Path, text: str) -> tuple[list[dict], list[dict]]:
    """Extract tables from file. Returns (one_time, recurring) candidates."""
    suffix = filepath.suffix.lower()
    rows = []

    if suffix == ".docx":
        rows = _extract_tables_docx(filepath)

    # Also try markdown tables in any text-based format
    md_rows = _extract_tables_markdown(text)
    rows.extend(md_rows)

    if not rows:
        return [], []

    return _table_rows_to_candidates(rows)


def _find_dates(text: str) -> list[dict]:
    """Extract date references with surrounding context."""
    from dateutil import parser as dateparser

    results = []
    seen_dates = set()

    for pattern in DATE_PATTERNS:
        for match in pattern.finditer(text):
            date_str = match.group(1) if match.lastindex else match.group(0)
            try:
                parsed = dateparser.parse(date_str, fuzzy=False)
                if parsed is None or parsed.year < 2024:
                    continue
                iso = parsed.date().isoformat()
                context = _get_sentence_context(text, match.start(), match.end())

                # Deduplicate by date+context
                key = f"{iso}:{context[:50]}"
                if key in seen_dates:
                    continue
                seen_dates.add(key)

                inferred_tag = _infer_tag(context)
                inferred_hours = _infer_hours(context, inferred_tag)
                results.append({
                    "date": iso,
                    "context": context,
                    "tag": inferred_tag,
                    "hours": str(inferred_hours),
                })
            except (ValueError, OverflowError):
                continue

    results.sort(key=lambda r: r["date"])
    return results


@click.command("ingest")
@click.argument("filepath", type=click.Path(exists=True))
@click.option("--scan", is_flag=True, help="Scan only: output JSON candidates without prompting")
def ingest_document(filepath, scan):
    """Ingest a syllabus or document and extract deadlines.

    anchor ingest syllabus.pdf
    anchor ingest syllabus.pdf --scan   (JSON output, non-interactive)
    """
    import json as _json

    ensure_dirs()
    src = Path(filepath)

    text = _extract_text(src)
    if not text.strip():
        if scan:
            click.echo(_json.dumps({"error": "No text extracted", "candidates": []}))
        else:
            console.print("[red]No text extracted from document.[/red]")
        raise SystemExit(1)

    # Copy to syllabi dir
    dest = SYLLABI_DIR / src.name
    shutil.copy2(src, dest)

    # Extract from tables
    table_one_time, table_recurring = _extract_all_tables(src, text)

    # Extract from prose
    prose_found = _find_dates(text)

    # Merge: table candidates first, then prose
    # Deduplicate: if a date was found in a table, skip prose matches for that date
    table_dates = {c["date"] for c in table_one_time}
    found = list(table_one_time)
    for c in prose_found:
        if c["date"] not in table_dates:
            found.append(c)

    # --scan mode: output JSON and exit
    if scan:
        click.echo(_json.dumps({
            "file": src.name,
            "copied_to": str(dest),
            "candidates": found,
            "recurring": table_recurring,
        }))
        return

    total = len(found) + len(table_recurring)
    if total == 0:
        console.print("[yellow]No dates found. Check file format.[/yellow]")
        return

    console.print(f"[dim]Saved copy to {dest}[/dim]")
    console.print(f"\n[green]Found {len(found)} deadlines + {len(table_recurring)} recurring:[/green]\n")

    existing = load_deadlines()
    existing_ids = {d["id"] for d in existing}
    added = 0

    # One-time deadlines
    for item in found:
        console.print(f"  [yellow]{item['date']}[/yellow]")
        console.print(f"  {item.get('context', item.get('name', ''))}")
        if item.get("tag"):
            console.print(f"  [dim]tag: {item['tag']}  hours: {item.get('hours', '2')}[/dim]")

        choice = click.prompt("  Add this? [y/n/edit]", type=click.Choice(["y", "n", "edit"]), default="n")

        if choice == "n":
            console.print()
            continue

        default_name = item.get("name", item.get("context", "")[:60])
        default_hours = float(item.get("hours", 2.0))
        default_tag = item.get("tag", "deep_work")

        if choice == "edit":
            name = click.prompt("  Name", default=default_name)
            hours = click.prompt("  Estimated hours", type=float, default=default_hours)
            tag = click.prompt("  Tag", type=click.Choice(VALID_TAGS), default=default_tag)
        else:
            name = default_name
            hours = default_hours
            tag = default_tag

        notes = item.get("notes", "")
        deadline = make_deadline(
            name, item["date"],
            hours_est=hours, tag=tag, source="ingested", notes=notes,
            existing_ids=existing_ids,
        )
        existing.append(deadline)
        existing_ids.add(deadline["id"])
        added += 1
        console.print(f"  [green]Added: {deadline['id']}[/green]\n")

    save_deadlines(existing)

    # Recurring deadlines
    if table_recurring:
        from anchor.storage import load_recurring, save_recurring
        rec_list = load_recurring()
        rec_added = 0

        for item in table_recurring:
            console.print(f"  [cyan]{item['day']}[/cyan]  {item['name']}")
            console.print(f"  [dim]freq: {item['frequency']}  time: {item['time']}  tag: {item['tag']}[/dim]")

            choice = click.prompt("  Add recurring? [y/n/edit]", type=click.Choice(["y", "n", "edit"]), default="n")

            if choice == "n":
                console.print()
                continue

            if choice == "edit":
                item["name"] = click.prompt("  Name", default=item["name"])
                item["time"] = click.prompt("  Time (HH:MM)", default=item["time"])
                item["tag"] = click.prompt("  Tag", type=click.Choice(VALID_TAGS), default=item["tag"])
                item["no_late"] = click.confirm("  No late?", default=item.get("no_late", False))

            entry = {
                "name": item["name"],
                "frequency": item["frequency"],
                "day": item["day"],
                "time": item["time"],
                "tag": item["tag"],
                "no_late": item.get("no_late", False),
            }
            rec_list.append(entry)
            rec_added += 1
            console.print(f"  [green]Added recurring: {item['name']}[/green]\n")

        save_recurring(rec_list)
        console.print(f"[green]Added {added} deadlines + {rec_added} recurring from {src.name}.[/green]")
    else:
        console.print(f"[green]Added {added} deadlines from {src.name}.[/green]")
