"""Mirror planning.planned_sessions into the Notion Sessions database.

Postgres owns the plan, so this side only writes the plan's own facts: title, date, sport,
status, duration, target TSS, the matched activity, the week and the session id. RPE, Feel and
Notes belong to the owner and are never written — see `schema.SESSION_PUSHED_PROPS`.

A row is found by `notion_page_id` when we have one, and otherwise by its `Session ID`, which is
the slot's stable 7-character code. That means a page the owner moved, renamed or recreated is
still matched rather than duplicated.

Rows whose status is 'moved' are pushed as **Moved**, not archived. The option exists in the
schema, the row stays visible as history and readable by the pull side, and archiving would be a
one-way door for a later push. What matters for the week view is that a superseded session never
shows as Planned.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Optional

from tri.logging_setup import get_logger
from tri.notion import schema as sc
from tri.notion.client import NotionClient, NotionError, is_page_gone
from tri.planner.plan_store import StoredSession

log = get_logger(__name__)

_DAY_ABBREV = {
    "monday": "Mon", "tuesday": "Tue", "wednesday": "Wed", "thursday": "Thu",
    "friday": "Fri", "saturday": "Sat", "sunday": "Sun",
}


@dataclass
class SessionPushResult:
    created: int = 0
    patched: int = 0
    page_ids: dict = field(default_factory=dict)      # planned_sessions.id -> page id
    snapshots: dict = field(default_factory=dict)     # planned_sessions.id -> pushed values

    @property
    def total(self) -> int:
        return self.created + self.patched


def session_title(stored: StoredSession, workout=None) -> str:
    """'Tue · Bike · Sweet spot 3×10' — day, sport, and what the session is."""
    day = _DAY_ABBREV.get(stored.day, stored.day[:3].title())
    sport = sc.notion_sport(stored.sport)
    if stored.is_rest:
        return f"{day} · Rest"
    if stored.is_strength:
        name = (stored.strength_class or "strength").replace("_", " ").title()
        return f"{day} · Strength · {name}"
    name = workout.name if workout is not None else (stored.workout_id or sport)
    return f"{day} · {sport} · {name}"


def session_properties(stored: StoredSession, workout=None, actual: Optional[str] = None) -> dict:
    """The properties sync owns for one session row.

    Date is omitted while a move is pending: the owner changed it in Notion and the replan hasn't
    been approved yet, so writing the plan's date back would undo the edit before anything acts
    on it.
    """
    from tri.notion.pull import has_pending_move

    duration = workout.duration_min if workout is not None else None
    properties = {
        sc.SESSION_TITLE: sc.title(session_title(stored, workout)),
        sc.SESSION_DATE: sc.date_value(stored.day_date),
        sc.SESSION_SPORT: sc.select(sc.notion_sport(stored.sport)),
        sc.SESSION_STATUS: sc.select(sc.notion_status(stored.status, stored.varied)),
        sc.SESSION_DURATION: sc.number(duration),
        sc.SESSION_TARGET_TSS: sc.number(stored.target_tss),
        sc.SESSION_ACTUAL: sc.rich_text(actual),
        sc.SESSION_WEEK: sc.rich_text(stored.plan_id),
        sc.SESSION_ID: sc.rich_text(stored.short_id),
    }
    if has_pending_move(stored):
        properties.pop(sc.SESSION_DATE)
    return properties


def pushed_snapshot(stored: StoredSession) -> dict:
    """What sync last wrote for the owner-editable properties.

    Date and Status are written by sync, so detecting an owner edit means comparing against this.
    RPE, Feel and Notes are never written, so any value found there is the owner's by definition —
    recorded as None to say so explicitly.
    """
    from tri.notion.pull import has_pending_move

    snapshot = stored.notion_pushed or {}
    # A pending move keeps the owner's date in the snapshot: the push didn't write Date, so
    # claiming we did would make the next pull re-detect the same move.
    pushed_date = (snapshot.get(sc.SESSION_DATE) if has_pending_move(stored)
                   else stored.day_date.isoformat())
    return {
        sc.SESSION_DATE: pushed_date,
        sc.SESSION_STATUS: sc.notion_status(stored.status, stored.varied),
        sc.SESSION_RPE: None,
        sc.SESSION_FEEL: None,
        sc.SESSION_NOTES: None,
    }


def workout_body(workout, athlete_config: dict) -> list:
    """Page-body blocks: the workout breakdown, written on create only."""
    if workout is None:
        return []
    from tri.planner.renderer import format_structure_plain

    text = format_structure_plain(workout, athlete_config)
    if not text:
        return []
    # Notion caps a block at 2000 characters; one block per line keeps the structure readable.
    return [sc.paragraph(line) for line in text.splitlines() if line.strip()][:100]


def find_page_by_session_id(client: NotionClient, data_source_id: str,
                            short_id: str) -> Optional[str]:
    """The page whose Session ID equals `short_id`, or None."""
    if not short_id:
        return None
    response = client.query(
        data_source_id,
        filter_={"property": sc.SESSION_ID, "rich_text": {"equals": short_id}},
        page_size=1,
    )
    results = response.get("results") or []
    return results[0]["id"] if results else None


def upsert_sessions(
    client: NotionClient,
    data_source_id: str,
    sessions: list[StoredSession],
    workout_lookup: dict,
    athlete_config: dict,
    actuals: Optional[dict] = None,
    write_body: bool = True,
) -> SessionPushResult:
    """Create or patch one Notion page per stored session.

    `actuals` maps planned_sessions.id -> the one-line description of the matched activity.
    """
    result = SessionPushResult()
    actuals = actuals or {}

    for stored in sessions:
        workout = workout_lookup.get(stored.workout_id) if stored.workout_id else None
        properties = session_properties(stored, workout, actuals.get(stored.id))

        page_id = stored.notion_page_id or find_page_by_session_id(
            client, data_source_id, stored.short_id
        )

        patched = False
        if page_id:
            try:
                client.update_page(page_id, properties)
                patched = True
            except NotionError as e:
                if not is_page_gone(e):
                    raise
                # The owner deleted the row, or it's in the trash. Create a fresh one.
                log.info("Notion page %s is gone; recreating the row", page_id)
                page_id = None

        if patched:
            result.patched += 1
        else:
            body = workout_body(workout, athlete_config) if write_body else []
            page = client.create_page(data_source_id, properties, children=body or None)
            page_id = page.get("id")
            result.created += 1

        if stored.id is not None and page_id:
            result.page_ids[stored.id] = page_id
            result.snapshots[stored.id] = pushed_snapshot(stored)

    log.info("Notion sessions: %d created, %d patched", result.created, result.patched)
    return result
