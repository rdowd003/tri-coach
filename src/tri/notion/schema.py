"""The two databases' property names and value mappings.

Read from the live schemas, not invented — the databases already exist and the integration only
reads and writes them. Keeping the names and the select options here means a rename in Notion is
a one-file change, and the mappers stay pure and testable.

Two mappings the schemas force, neither obvious from the spec:

**Feel.** Notion offers Very weak … Very strong; Garmin's `feel_label` is bad/flat/ok/good/great.
The spec asks for "the same buckets as the Garmin Feel field", so the two are mapped explicitly.

**Phase.** Notion has Base/Build/Peak/Taper/Race week/Testing. The planner also has `race_sim`
and `recovery`, which have no option; they map to the phase underneath and are called out in the
week Summary instead.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Optional

# === Sessions ===

SESSION_TITLE = "Session"
SESSION_DATE = "Date"
SESSION_SPORT = "Sport"
SESSION_STATUS = "Status"
SESSION_DURATION = "Duration (min)"
SESSION_TARGET_TSS = "Target TSS"
SESSION_RPE = "RPE"
SESSION_FEEL = "Feel"
SESSION_NOTES = "Notes"
SESSION_ACTUAL = "Actual"
SESSION_WEEK = "Week"
SESSION_ID = "Session ID"
SESSION_PROPOSED = "Proposed change"

# Properties sync writes. RPE, Feel and Notes are the owner's and are never written back.
SESSION_PUSHED_PROPS = (
    SESSION_TITLE, SESSION_DATE, SESSION_SPORT, SESSION_STATUS,
    SESSION_DURATION, SESSION_TARGET_TSS, SESSION_ACTUAL, SESSION_WEEK, SESSION_ID,
)
# Properties the owner owns. A pulled value differing from the snapshot is an owner edit.
SESSION_OWNED_PROPS = (SESSION_DATE, SESSION_STATUS, SESSION_RPE, SESSION_FEEL, SESSION_NOTES)

# === Weeks ===

WEEK_TITLE = "Week"
WEEK_DATES = "Dates"
WEEK_PHASE = "Phase"
WEEK_PLANNED_TSS = "Planned TSS"
WEEK_COMPLETED_TSS = "Completed TSS"
WEEK_CTL = "CTL"
WEEK_ATL = "ATL"
WEEK_TSB = "TSB"
WEEK_SUMMARY = "Summary"
WEEK_SYNC_REQUESTED = "Sync requested"
WEEK_APPROVE_REPLAN = "Approve replan"
WEEK_REPLAN = "Replan"
WEEK_LAST_SYNC = "Last sync"
WEEK_SYNC_RESULT = "Sync result"

REPLAN_NONE = "None"
REPLAN_AWAITING = "Awaiting approval"
REPLAN_APPLIED = "Applied"
REPLAN_DISCARDED = "Discarded"

# === value mappings ===

SPORT_TO_NOTION = {
    "swim": "Swim", "bike": "Bike", "run": "Run",
    "brick": "Brick", "strength": "Strength", "rest": "Rest",
}
SPORT_FROM_NOTION = {v: k for k, v in SPORT_TO_NOTION.items()}

STATUS_PLANNED = "Planned"
STATUS_DONE = "Done"
STATUS_DONE_VARIED = "Done (varied)"
STATUS_SKIPPED = "Skipped"
STATUS_MOVED = "Moved"

# Garmin's feel buckets (ingest._feel_label_from_raw) ↔ the Notion select.
FEEL_TO_NOTION = {
    "bad": "Very weak", "flat": "Weak", "ok": "Normal",
    "good": "Strong", "great": "Very strong",
}
FEEL_FROM_NOTION = {v: k for k, v in FEEL_TO_NOTION.items()}

PHASE_TO_NOTION = {
    "base": "Base", "build": "Build", "peak": "Peak", "taper": "Taper",
    "race_week": "Race week", "testing": "Testing",
    # No option of their own: shown as the phase underneath, explained in Summary.
    "race_sim": "Build", "recovery": "Base",
}


def notion_status(status: str, varied: bool = False) -> str:
    """planned_sessions.status (+ varied) → the Notion Status option."""
    if status == "completed":
        return STATUS_DONE_VARIED if varied else STATUS_DONE
    if status == "skipped":
        return STATUS_SKIPPED
    if status == "moved":
        return STATUS_MOVED
    return STATUS_PLANNED


def status_from_notion(value: Optional[str]) -> tuple[str, bool]:
    """The Notion Status option → (status, varied). Unknown or empty reads as planned."""
    if value == STATUS_DONE:
        return "completed", False
    if value == STATUS_DONE_VARIED:
        return "completed", True
    if value == STATUS_SKIPPED:
        return "skipped", False
    if value == STATUS_MOVED:
        return "moved", False
    return "planned", False


def notion_sport(sport: str) -> str:
    return SPORT_TO_NOTION.get(sport, sport.title())


def notion_phase(phase: str) -> str:
    return PHASE_TO_NOTION.get(phase, "Base")


def notion_feel(feel: Optional[str]) -> Optional[str]:
    return FEEL_TO_NOTION.get(feel) if feel else None


def feel_from_notion(value: Optional[str]) -> Optional[str]:
    return FEEL_FROM_NOTION.get(value) if value else None


# === property builders ===

def title(text: str) -> dict:
    return {"title": [{"type": "text", "text": {"content": text[:2000]}}]}


def rich_text(text: Optional[str]) -> dict:
    if not text:
        return {"rich_text": []}
    return {"rich_text": [{"type": "text", "text": {"content": str(text)[:2000]}}]}


def date_value(value: Optional[date], end: Optional[date] = None) -> dict:
    if value is None:
        return {"date": None}
    payload = {"start": value.isoformat()}
    if end is not None:
        payload["end"] = end.isoformat()
    return {"date": payload}


def datetime_value(value) -> dict:
    """A date property carrying a timestamp, offset included.

    Notion renders a date-only value as a bare day, which loses the time a sync ran and shifts
    it when the viewer's timezone differs from UTC. An offset-aware datetime renders as a local
    time. `value` must be timezone-aware — a naive one would be read as UTC.
    """
    if value is None:
        return {"date": None}
    if not isinstance(value, datetime):
        raise TypeError(
            f"expected a timezone-aware datetime, got {type(value).__name__} — a plain date "
            "would render as a bare day and lose the time of the run"
        )
    if value.utcoffset() is None:
        raise TypeError("expected a timezone-aware datetime; a naive one would be read as UTC")
    return {"date": {"start": value.isoformat(timespec="seconds")}}


def number(value, decimals: Optional[int] = None) -> dict:
    """A number property. `decimals` rounds on the way out — the database keeps full precision,
    but CTL/ATL/TSB read as 22.48489523911159 in Notion unless they're rounded here."""
    if value is None:
        return {"number": None}
    value = float(value)
    return {"number": round(value, decimals) if decimals is not None else value}


def select(name: Optional[str]) -> dict:
    return {"select": {"name": name} if name else None}


def checkbox(value: bool) -> dict:
    return {"checkbox": bool(value)}


# === property readers ===

def read_title(prop: Optional[dict]) -> str:
    return "".join(part.get("plain_text", "") for part in (prop or {}).get("title", []))


def read_rich_text(prop: Optional[dict]) -> str:
    return "".join(part.get("plain_text", "") for part in (prop or {}).get("rich_text", []))


def read_date(prop: Optional[dict]) -> Optional[date]:
    payload = (prop or {}).get("date")
    if not payload or not payload.get("start"):
        return None
    return date.fromisoformat(payload["start"][:10])


def read_number(prop: Optional[dict]) -> Optional[float]:
    value = (prop or {}).get("number")
    return float(value) if value is not None else None


def read_select(prop: Optional[dict]) -> Optional[str]:
    payload = (prop or {}).get("select")
    return payload.get("name") if payload else None


def read_checkbox(prop: Optional[dict]) -> bool:
    return bool((prop or {}).get("checkbox"))


def paragraph(text: str) -> dict:
    """A page-body paragraph block."""
    return {
        "object": "block",
        "type": "paragraph",
        "paragraph": {"rich_text": [{"type": "text", "text": {"content": text[:2000]}}]},
    }
