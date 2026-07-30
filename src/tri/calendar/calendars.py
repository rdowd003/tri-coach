"""Create + track the two app-owned calendars; persist their IDs to config/google_calendars.json.

We chose the gitignored JSON file (vs a planning.app_state table) for the IDs — it sits beside the
OAuth secret/token under config/, so all Google artifacts live together.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from tri.calendar import EVENTS_CALENDAR_KEY, WORKOUT_CALENDAR_KEY
from tri.logging_setup import get_logger
from tri.settings import get_settings

log = get_logger(__name__)

# summary -> which key it maps to. The app reads availability from EVENTS, writes sessions to WORKOUT.
_CALENDAR_SPECS = {
    WORKOUT_CALENDAR_KEY: {
        "summary": "Tri-Coach Workouts",
        "description": "Planned training sessions, pushed by tri-coach. Read-only on your phone.",
    },
    EVENTS_CALENDAR_KEY: {
        "summary": "Tri-Coach Availability",
        "description": "Drop busy blocks here to tell tri-coach when you can't train.",
    },
}


def load_calendar_ids(path: Path | None = None) -> dict[str, str]:
    path = Path(path or get_settings().google_calendars_path)
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def save_calendar_ids(ids: dict[str, str], path: Path | None = None) -> None:
    path = Path(path or get_settings().google_calendars_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ids, indent=2))
    os.chmod(path, 0o600)


def ensure_calendars(service, path: Path | None = None) -> dict[str, str]:
    """Create the workout + events calendars if absent; return {key: calendar_id}. Idempotent."""
    path = Path(path or get_settings().google_calendars_path)
    ids = load_calendar_ids(path)
    changed = False

    for key, spec in _CALENDAR_SPECS.items():
        if ids.get(key):
            continue
        created = service.calendars().insert(body={
            "summary": spec["summary"],
            "description": spec["description"],
        }).execute()
        ids[key] = created["id"]
        changed = True
        log.info("Created %s calendar: %s", key, created["id"])

    if changed:
        save_calendar_ids(ids, path)
    return ids
