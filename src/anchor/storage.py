"""YAML-backed persistence for anchor data."""

from pathlib import Path
from typing import Any

import yaml

DATA_DIR = Path.home() / ".anchor"
DEADLINES_FILE = DATA_DIR / "deadlines.yaml"
PROJECTS_FILE = DATA_DIR / "projects.yaml"
CONFIG_FILE = DATA_DIR / "config.yaml"
DAILY_LOG_DIR = DATA_DIR / "daily_log"
SYLLABI_DIR = DATA_DIR / "syllabi"

DEFAULT_CONFIG = {
    "timezone": "America/New_York",
    "work_hours": {"start": 9, "end": 18},
    "buffer_pct": 20,
    "daily_non_negotiables": [],
    "travel_mode": False,
}


def ensure_dirs() -> None:
    for d in (DATA_DIR, DAILY_LOG_DIR, SYLLABI_DIR):
        d.mkdir(parents=True, exist_ok=True)


def _load_yaml(path: Path) -> Any:
    if not path.exists():
        return None
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _save_yaml(path: Path, data: Any) -> None:
    ensure_dirs()
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, default_flow_style=False, sort_keys=False, allow_unicode=True)


def load_config() -> dict:
    ensure_dirs()
    cfg = _load_yaml(CONFIG_FILE)
    if cfg is None:
        cfg = dict(DEFAULT_CONFIG)
        _save_yaml(CONFIG_FILE, cfg)
    return cfg


def save_config(cfg: dict) -> None:
    _save_yaml(CONFIG_FILE, cfg)


def load_deadlines() -> list[dict]:
    data = _load_yaml(DEADLINES_FILE)
    if isinstance(data, dict):
        return data.get("deadlines", [])
    return data if isinstance(data, list) else []


def save_deadlines(deadlines: list[dict]) -> None:
    from anchor.models import auto_critical, sort_by_due
    deadlines = auto_critical(deadlines)
    deadlines = sort_by_due(deadlines)
    # Preserve recurring block if it exists
    raw = _load_yaml(DEADLINES_FILE)
    if isinstance(raw, dict):
        raw["deadlines"] = deadlines
        _save_yaml(DEADLINES_FILE, raw)
    else:
        _save_yaml(DEADLINES_FILE, {"deadlines": deadlines, "recurring": []})


def load_projects() -> list[dict]:
    data = _load_yaml(PROJECTS_FILE)
    return data if isinstance(data, list) else []


def save_projects(projects: list[dict]) -> None:
    _save_yaml(PROJECTS_FILE, projects)


def load_recurring() -> list[dict]:
    """Load the recurring list from deadlines.yaml (top-level 'recurring' key)."""
    data = _load_yaml(DEADLINES_FILE)
    if isinstance(data, dict):
        return data.get("recurring", [])
    return []


def save_recurring(recurring: list[dict]) -> None:
    """Write recurring list back into deadlines.yaml alongside the deadlines list."""
    raw = _load_yaml(DEADLINES_FILE)
    if not isinstance(raw, dict):
        # Migrate: old format was a bare list of deadlines
        raw = {"deadlines": raw if isinstance(raw, list) else [], "recurring": []}
    raw["recurring"] = recurring
    _save_yaml(DEADLINES_FILE, raw)


def append_daily_log(text: str) -> Path:
    """Append a line to today's daily log, creating it if needed."""
    from datetime import date, datetime
    ensure_dirs()
    path = DAILY_LOG_DIR / f"{date.today().isoformat()}.md"
    if not path.exists():
        path.write_text(f"# {date.today().isoformat()}\n\n", encoding="utf-8")
    timestamp = datetime.now().strftime("%H:%M")
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"- **{timestamp}** — {text}\n")
    return path
